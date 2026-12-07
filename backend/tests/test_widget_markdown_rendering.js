"use strict";
/**
 * Offline regression tests for widget/widget.js renderMarkdown():
 * - Ordered lists (tight, loose with blank lines, nested, interleaved with paragraphs/images)
 * - Unordered lists
 * - Standalone image intro labels & parenthetical captions removal
 * - Preservation of meaningful text, normal parentheticals, and image URLs
 *
 * ZERO network calls, ZERO Groq/LLM calls, ZERO DB/Qdrant access.
 */
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const widgetSrc = fs.readFileSync(path.join(__dirname, "..", "..", "widget", "widget.js"), "utf8");

// Extract escapeHtml, sanitizeUrl, and renderMarkdown from widget.js for direct unit testing
const startIdx = widgetSrc.indexOf("function escapeHtml(");
const endIdx = widgetSrc.indexOf("function formatMessageText(");
assert(startIdx !== -1 && endIdx !== -1 && endIdx > startIdx, "Could not locate renderMarkdown in widget.js");

const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(widgetSrc.slice(startIdx, endIdx), sandbox);

const renderMarkdown = sandbox.renderMarkdown;
assert.strictEqual(typeof renderMarkdown, "function", "renderMarkdown should be a function");

let passed = 0;
function test(name, fn) {
  fn();
  passed += 1;
  console.log("PASS:", name);
}

// 1. Ordered lists (including loose lists with blank lines) render as single <ol> -> 1, 2, 3, 4
test("01_loose_ordered_list_renders_single_ol", () => {
  const md = [
    "1. First step",
    "",
    "2. Second step",
    "",
    "3. Third step",
    "",
    "4. Fourth step",
  ].join("\n");
  const html = renderMarkdown(md);
  const olCount = (html.match(/<ol\b/g) || []).length;
  const liCount = (html.match(/<li\b/g) || []).length;
  assert.strictEqual(olCount, 1, "Expected 1 <ol>, got " + olCount + " in: " + html);
  assert.strictEqual(liCount, 4, "Expected 4 <li> items, got " + liCount);
});

// 2. Nested ordered lists work correctly
test("02_nested_ordered_list", () => {
  const md = [
    "1. Parent one",
    "  1. Child one",
    "  2. Child two",
    "2. Parent two",
  ].join("\n");
  const html = renderMarkdown(md);
  assert(html.includes('<ol class="ai-chat-ol">'), "Missing outer <ol>");
  assert(html.includes('<ol class="ai-chat-ol ai-chat-nested">'), "Missing nested <ol>");
  assert.strictEqual((html.match(/<li\b/g) || []).length, 4);
});

// 3. Unordered lists remain bullets
test("03_unordered_lists_remain_ul", () => {
  const md = "- Alpha\n- Beta\n\n- Gamma";
  const html = renderMarkdown(md);
  assert.strictEqual((html.match(/<ul\b/g) || []).length, 1);
  assert.strictEqual((html.match(/<ol\b/g) || []).length, 0);
  assert.strictEqual((html.match(/<li\b/g) || []).length, 3);
});

// 4. Multiple separate ordered lists & interleaved paragraphs/images preserve numbering
test("04_multiple_separate_and_interleaved_ordered_lists", () => {
  const md = [
    "### List A",
    "1. Step A1",
    "2. Step A2",
    "",
    "### List B",
    "1. Step B1",
    "2. Step B2",
    "",
    "Note in between:",
    "",
    "3. Step B3 continued",
  ].join("\n");
  const html = renderMarkdown(md);
  assert(html.includes('<ol class="ai-chat-ol">'), "Fresh list should start at 1");
  assert(html.includes('<ol class="ai-chat-ol" start="3">'), "Continued list should have start=3: " + html);
});

// 5 & 6 & 7. Visual aid label & standalone parenthetical caption removed; image preserved
test("05_06_07_visual_aid_and_parenthetical_caption_removed_image_kept", () => {
  const imgUrl = "https://docs.xylusthemes.com/wp-content/uploads/2020/05/iee_auto_assign_category-1024x383.png";
  const md = [
    "1. Open General Settings (under Import Eventbrite Events).",
    "",
    "**Visual aid (from the documentation):**",
    `![Field mapping screen](${imgUrl})`,
    "*(Field mapping screen)*",
    "",
    "2. Click Save Changes to apply.",
  ].join("\n");
  const html = renderMarkdown(md);
  assert(!html.includes("Visual aid"), "Visual aid label should be removed: " + html);
  assert(!html.includes("(Field mapping screen)"), "Standalone parenthetical caption should be removed: " + html);
  assert(html.includes(`src="${imgUrl}"`), "Actual documentation image must remain visible");
  assert(html.includes("(under Import Eventbrite Events)"), "Normal parenthetical inside instruction must remain intact");
  assert(html.includes("Click Save Changes to apply."), "Following instruction must remain intact");
});

// 8. Multiple images in one answer all displayed without unnecessary captions
test("08_multiple_images_clean", () => {
  const url1 = "https://docs.xylusthemes.com/wp-content/uploads/2020/05/img1.png";
  const url2 = "https://docs.xylusthemes.com/wp-content/uploads/2020/05/img2.png";
  const md = [
    "First, configure the API key.",
    "Visual aid (from the documentation):",
    `![API Settings](${url1})`,
    "(API Settings screen)",
    "",
    "Next, enable auto-assign categories.",
    "Documentation screenshot:",
    `![Category Settings](${url2})`,
    "(Category checkbox)",
  ].join("\n");
  const html = renderMarkdown(md);
  assert(html.includes(`src="${url1}"`), "Image 1 missing");
  assert(html.includes(`src="${url2}"`), "Image 2 missing");
  assert(!html.includes("Visual aid"), "Visual aid label 1 remained");
  assert(!html.includes("Documentation screenshot:"), "Doc screenshot label 2 remained");
  assert(!html.includes("(API Settings screen)"), "Caption 1 remained");
  assert(!html.includes("(Category checkbox)"), "Caption 2 remained");
  assert(html.includes("First, configure the API key."), "Explanatory text 1 missing");
  assert(html.includes("Next, enable auto-assign categories."), "Explanatory text 2 missing");
});

// 9. Standalone parenthetical NOT preceded by an image is preserved
test("09_normal_parenthetical_not_after_image_preserved", () => {
  const md = "Enable the checkbox.\n(Note: This requires Pro version.)";
  const html = renderMarkdown(md);
  assert(html.includes("(Note: This requires Pro version.)"), "Normal parenthetical paragraph should not be removed");
});

console.log(`\nALL ${passed} WIDGET MARKDOWN TESTS PASSED.`);
