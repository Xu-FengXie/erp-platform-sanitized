const test = require("node:test");
const assert = require("node:assert/strict");

const Pagination = require("../app/static/pagination.js");

test("normalizes a page above the available range", () => {
  assert.deepEqual(Pagination.normalize({ page: 9, pageSize: 50, total: 120 }), {
    page: 3,
    pageSize: 50,
    total: 120,
    pages: 3,
  });
});

test("normalizes empty results to page one", () => {
  assert.deepEqual(Pagination.normalize({ page: 0, pageSize: 100, total: 0 }), {
    page: 1,
    pageSize: 100,
    total: 0,
    pages: 1,
  });
});

test("rejects unsupported page sizes", () => {
  assert.equal(Pagination.normalize({ page: 1, pageSize: 999, total: 20 }).pageSize, 50);
});
