const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const assert = require("node:assert/strict");

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, "..", relativePath), "utf8");
}

test("material coding page merges classification approval into new material summary and keeps rule maintenance", () => {
  const html = read("app/static/index.html");
  const script = read("app/static/classification_review.js");

  assert.doesNotMatch(html, /id="classificationReviewSummary"/);
  assert.doesNotMatch(html, /id="classificationReviewStatus"/);
  assert.doesNotMatch(html, /id="classificationReviewRows"/);
  assert.match(html, /id="classificationRuleEditor"/);
  assert.match(html, /分类知识规则/);
  assert.doesNotMatch(script, /\/api\/classification-reviews\/summary/);
  assert.doesNotMatch(script, /\/api\/classification-reviews\?/);
  assert.match(script, /\/api\/classification-rules/);
  assert.match(html, /id="classificationKnowledgeStats"/);
  assert.match(html, /id="classificationKnowledgeRebuild"/);
  assert.match(html, /id="classificationKnowledgeEnrich"/);
  assert.match(html, /id="classificationKnowledgeCard"/);
  assert.match(html, /本质属性/);
  assert.match(html, /技术门类/);
  assert.match(html, /标准归类/);
  assert.match(html, /典型用途/);
  assert.match(script, /\/api\/classification-knowledge\/stats/);
  assert.match(script, /\/api\/classification-knowledge\/rebuild/);
  assert.match(script, /\/api\/classification-knowledge\/\$\{encodeURIComponent\(prefix\)\}\/enrich/);
  assert.match(script, /^\(\(\) => \{/);
});
