# Material Classification Knowledge Card Design

## Goal

Strengthen material classification without replacing the existing explainable approval controls. Classification must remain fast when offline, use network evidence when available, learn only from trusted decisions, and keep every recommendation traceable.

## Chosen Architecture

Use a retrieve-and-rerank pipeline:

1. Build one persistent `knowledge_card` for every category from the category hierarchy, current materials, classification rules, and trusted classification experience.
2. Use an in-process character n-gram index to retrieve a small set of likely terminal categories quickly. This supports Chinese, English, model codes, abbreviations, and punctuation variants without a large model dependency.
3. Re-rank those categories with the existing exact model, name, description, brand, structured feature, rule, hierarchy, and trusted-experience scores.
4. Run supplier-platform and lightweight searches in parallel. Network results may add evidence and card suggestions, but may not silently overwrite manually confirmed knowledge.
5. Keep the material-code parent category as the final approval authority. Intelligent classification remains advisory unless all existing automatic-apply gates pass.

This follows taxonomy enrichment and retrieve/rerank principles while staying local, explainable, and suitable for the current SQLite deployment.

## Knowledge Card

Each `material_category_knowledge_cards` row is keyed by category prefix and stores:

- `essential_attributes`: defining product properties and representative technical terms.
- `technical_domain`: hierarchy-derived technical domain.
- `standard_classification`: full category path and terminal status.
- `typical_uses`: representative use statements extracted from material descriptions.
- `aliases`, `positive_keywords`, `negative_keywords`, `specification_features`, and `brand_terms`.
- representative materials and evidence sources as JSON.
- source material count, trusted experience count, online evidence count, confidence, review status, version, and timestamps.
- normalized `search_text` and content hash for fast indexing and safe incremental rebuilds.

Cards exist for parent and terminal categories, but only terminal cards are final candidates. Parent cards support hierarchy context and future navigation.

## Generation And Enrichment

- Offline rebuild derives cards deterministically from the current database. It is safe to repeat and updates only changed cards.
- Creating or renaming a category immediately rebuilds that category and affected descendants.
- Adding or modifying a material rebuilds the old/new category cards.
- Online enrichment is bounded, cached, and source-aware. Search snippets are stored as evidence and extracted terms are marked `online_pending`; they do not become exclusion rules automatically.
- A manual card edit or approved classification has higher trust than generated or network evidence.

## Classification Flow

1. Normalize bilingual input and apply material-attribute/unit defaults.
2. Run duplicate and bilingual-conflict checks.
3. Retrieve up to 80 category candidates from the knowledge-card index.
4. Limit historical material scoring to the retrieved category scope, while preserving existing concept, pin-count, rule, and experience checks.
5. Merge knowledge-card, local material, rule, experience, and online evidence scores.
6. Apply existing level-by-level hierarchy and automatic-apply thresholds.
7. Return evidence ownership separately: duplicate risk, knowledge card, classification score, search evidence, and final approval validation.

## Safety And Fallback

- If no cards exist, classification falls back to the current full-scan behavior.
- Network failure never blocks classification.
- Disabled materials do not contribute to new knowledge-card evidence or local similarity scoring.
- Parent categories containing material rows are flagged in card statistics rather than treated as terminal evidence.
- Database rebuilds require a timestamped backup first.

## Success Criteria

- Cards are generated for all current categories and all category references remain valid.
- Typical input retrieves the correct terminal category in the top candidates for curated regression cases.
- Existing classification tests continue to pass.
- Local candidate scoring processes materially fewer rows than the full material table.
- New/renamed categories receive a card without a manual rebuild.
- Classification still works when network access is unavailable.

