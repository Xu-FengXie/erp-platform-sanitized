from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
import html
import re
from typing import Any, Callable
from urllib.parse import quote
import xml.etree.ElementTree as ElementTree

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.coding import clean_text, normalize
from app.models import Material


SUPPLIER_SEARCH_PROVIDERS = (
    {
        "provider": "KEYENCE",
        "aliases": ("KEYENCE", "基恩士"),
        "domain": "keyence.cn",
        "platform_url": "https://www.keyence.cn/",
    },
    {
        "provider": "SMC",
        "aliases": ("SMC",),
        "domain": "smcworld.com",
        "platform_url": "https://www.smcworld.com/webcatalog/zh-cn/",
    },
    {
        "provider": "PULS",
        "aliases": ("PULS", "普尔世"),
        "domain": "products.pulspower.com",
        "platform_url": "https://products.pulspower.com/en/",
    },
    {
        "provider": "MISUMI",
        "aliases": ("MISUMI", "米思米"),
        "domain": "misumi.com.cn",
        "platform_url": "https://www.misumi.com.cn/",
    },
    {
        "provider": "WEIPU",
        "aliases": ("WEIPU", "威浦"),
        "domain": "weipu.cn",
        "platform_url": "https://www.weipu.cn/product.html",
    },
    {
        "provider": "Thorlabs",
        "aliases": ("THORLABS", "索雷博"),
        "domain": "thorlabschina.cn",
        "platform_url": "https://www.thorlabschina.cn/",
    },
    {
        "provider": "LBTEK",
        "aliases": ("LBTEK", "麓邦"),
        "domain": "lubon.com",
        "platform_url": "https://www.lubon.com/",
    },
    {
        "provider": "Phoenix Contact",
        "aliases": ("PHOENIX CONTACT", "PHOENIXCONTACT", "菲尼克斯"),
        "domain": "phoenixcontact.com",
        "platform_url": "https://www.phoenixcontact.com/zh-cn/products",
    },
    {
        "provider": "Schneider Electric",
        "aliases": ("SCHNEIDER", "SCHNEIDER ELECTRIC", "施耐德"),
        "domain": "se.com",
        "platform_url": "https://www.se.com/cn/zh/",
    },
    {
        "provider": "Edmund Optics",
        "aliases": ("EDMUND", "EDMUND OPTICS", "爱特蒙特"),
        "domain": "edmundoptics.cn",
        "platform_url": "https://www.edmundoptics.cn/products/all/",
    },
    {
        "provider": "HARTING",
        "aliases": ("HARTING", "浩亭"),
        "domain": "harting.com.cn",
        "platform_url": "https://www.harting.com.cn/",
    },
    {
        "provider": "OMRON",
        "aliases": ("OMRON", "欧姆龙"),
        "domain": "industrial.omron.com.cn",
        "platform_url": "https://industrial.omron.com.cn/",
    },
    {
        "provider": "Advantech",
        "aliases": ("ADVANTECH", "研华"),
        "domain": "advantech.com",
        "platform_url": "https://www.advantech.com/zh-cn",
    },
)

IGNORED_BRANDS = {
    "",
    "*",
    "-",
    "--",
    "NA",
    "N/A",
    "NONE",
    "NULL",
    "无",
    "未知",
    "待确认",
    "JD",
    "京东",
}


def supplier_provider(*brand_values: str) -> dict[str, Any] | None:
    keys = {normalize(value) for value in brand_values if clean_text(value)}
    if not keys:
        return None
    for provider in SUPPLIER_SEARCH_PROVIDERS:
        aliases = {normalize(alias) for alias in provider["aliases"]}
        if keys & aliases:
            return {key: value for key, value in provider.items() if key != "aliases"}
    return None


def material_search_keywords(values: list[str], max_length: int = 320) -> str:
    terms: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = re.sub(r"\s+", " ", clean_text(raw)).strip(" ,;，；")
        if not value:
            continue
        value = value[:120]
        key = normalize(value)
        if not key or key in seen:
            continue
        seen.add(key)
        terms.append(value)
    query = " ".join(terms)
    return query[:max_length].strip()


def build_material_search_plan(
    keywords: str,
    brand_values: list[str],
    supplier_history: list[str] | None = None,
) -> dict[str, Any]:
    keywords = clean_text(keywords)
    provider = supplier_provider(*brand_values)
    supplier_entries: list[dict[str, Any]] = []
    fetch_queries: list[dict[str, str]] = []
    if provider:
        query = f"site:{provider['domain']} {keywords}".strip()
        supplier_entries.append({
            **provider,
            "mode": "品牌平台",
            "query": query,
            "search_url": bing_search_url(query),
        })
        fetch_queries.append({
            "channel": "品牌平台",
            "source": f"{provider['provider']}平台",
            "query": query,
        })

    # Historical supplier names are kept strictly local and never sent to external search engines.
    _ = supplier_history

    general_query = keywords
    lightweight = [
        {
            "provider": "Bing",
            "query": general_query,
            "search_url": bing_search_url(general_query),
        },
        {
            "provider": "百度",
            "query": general_query,
            "search_url": f"https://www.baidu.com/s?wd={quote(general_query)}",
        },
    ] if general_query else []
    if general_query:
        fetch_queries.append({
            "channel": "轻量搜索",
            "source": "轻量搜索",
            "query": general_query,
        })

    return {
        "query": keywords,
        "supplier": supplier_entries,
        "lightweight": lightweight,
        "fetch_queries": fetch_queries[:2],
    }


def bing_search_url(query: str) -> str:
    return f"https://www.bing.com/search?q={quote(clean_text(query))}"


@lru_cache(maxsize=512)
def fetch_bing_rss(query: str, limit: int = 4) -> list[dict[str, str]]:
    response = httpx.get(
        "https://www.bing.com/search",
        params={"format": "rss", "q": clean_text(query), "count": max(1, min(limit, 8))},
        timeout=4.5,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 MaterialClassification/1.0"},
    )
    response.raise_for_status()
    root = ElementTree.fromstring(response.content)
    results: list[dict[str, str]] = []
    for item in root.findall(".//item")[:limit]:
        title = clean_text(item.findtext("title") or "")
        url = clean_text(item.findtext("link") or "")
        snippet = strip_html(item.findtext("description") or "")
        if title or snippet:
            results.append({"title": title, "url": url, "snippet": snippet})
    return results


def collect_online_evidence(
    fetch_queries: list[dict[str, str]],
    search_fetcher: Callable[[str, int], list[dict[str, str]]] | None = None,
) -> tuple[list[dict[str, str]], str, dict[str, dict[str, Any]]]:
    plans = [item for item in fetch_queries if clean_text(item.get("query", ""))][:2]
    channel_summary: dict[str, dict[str, Any]] = {
        "品牌平台": {"status": "未匹配到品牌平台", "count": 0},
        "轻量搜索": {"status": "未执行", "count": 0},
    }
    if not plans:
        return [], "无可用检索词", channel_summary
    for plan in plans:
        channel = clean_text(plan.get("channel", "")) or "轻量搜索"
        channel_summary[channel] = {"status": "检索中", "count": 0}
    fetcher = search_fetcher or fetch_bing_rss
    evidence: list[dict[str, str]] = []
    failed = 0

    with ThreadPoolExecutor(max_workers=len(plans)) as executor:
        futures = {
            executor.submit(fetcher, plan["query"], 4): plan
            for plan in plans
        }
        for future in as_completed(futures):
            plan = futures[future]
            try:
                rows = future.result()
            except Exception:
                failed += 1
                channel = clean_text(plan.get("channel", "")) or "轻量搜索"
                channel_summary[channel]["status"] = "检索失败"
                continue
            for row in rows or []:
                channel = clean_text(plan.get("channel", "")) or "轻量搜索"
                evidence.append({
                    "channel": channel,
                    "source": clean_text(plan.get("source", "联网搜索")),
                    "title": clean_text(row.get("title", "")),
                    "url": clean_text(row.get("url", "")),
                    "snippet": clean_text(row.get("snippet", "")),
                })
                channel_summary[channel]["count"] += 1
            channel = clean_text(plan.get("channel", "")) or "轻量搜索"
            channel_summary[channel]["status"] = "已获取" if rows else "未检索到公开资料"

    deduplicated: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in evidence:
        key = clean_text(row.get("url", "")) or normalize(
            f"{row.get('title', '')} {row.get('snippet', '')}"
        )
        if not key or key in seen:
            continue
        seen.add(key)
        deduplicated.append(row)
        if len(deduplicated) >= 8:
            break

    if deduplicated:
        return deduplicated, "已获取", channel_summary
    if failed:
        return [], "联网失败，已使用本地数据", channel_summary
    return [], "未检索到公开资料，已使用本地数据", channel_summary


def top_material_brands(session: Session, limit: int = 12) -> list[dict[str, Any]]:
    rows = session.execute(
        select(Material.brand, Material.brand_en, func.count(Material.id))
        .group_by(Material.brand, Material.brand_en)
        .order_by(func.count(Material.id).desc())
    ).all()
    aggregated: dict[str, dict[str, Any]] = {}
    for brand, brand_en, count in rows:
        brand = clean_text(brand)
        brand_en = clean_text(brand_en)
        display = usable_brand(brand) or usable_brand(brand_en)
        if not display:
            continue
        provider = supplier_provider(brand, brand_en)
        key = normalize(provider["provider"] if provider else display)
        current = aggregated.setdefault(key, {
            "name": provider["provider"] if provider else display,
            "count": 0,
            "provider_available": bool(provider),
        })
        current["count"] += int(count or 0)
    return sorted(aggregated.values(), key=lambda item: (-item["count"], item["name"]))[:limit]


def usable_brand(value: str) -> str:
    value = clean_text(value)
    return "" if value.upper() in IGNORED_BRANDS else value


def strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(value or ""))
    return re.sub(r"\s+", " ", text).strip()
