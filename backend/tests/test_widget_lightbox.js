"use strict";
/**
 * Offline regression tests for Documentation Image Click-to-Zoom Lightbox in widget/widget.js.
 * Covers all 15 required scenarios with ZERO network calls, ZERO Groq/LLM calls, ZERO DB/Qdrant access.
 */
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const widgetSrc = fs.readFileSync(path.join(__dirname, "..", "..", "widget", "widget.js"), "utf8");
const styleSrc = fs.readFileSync(path.join(__dirname, "..", "..", "widget", "style.css"), "utf8");

// Minimal DOM mock sufficient to execute the real createDocImageLightbox() & event delegation
function createMockElement(tagName) {
  const attrs = {};
  const listeners = {};
  const classes = new Set();
  const children = [];
  const el = {
    tagName: tagName.toUpperCase(),
    id: "",
    className: "",
    textContent: "",
    src: "",
    alt: "",
    style: {},
    children,
    parentNode: null,
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => {
      attrs[k] = String(v);
      if (k === "src") el.src = String(v);
      if (k === "alt") el.alt = String(v);
    },
    getAttribute: (k) => (k in attrs ? attrs[k] : k === "src" ? el.src : k === "alt" ? el.alt : null),
    addEventListener: (type, fn) => {
      listeners[type] = listeners[type] || [];
      listeners[type].push(fn);
    },
    dispatchEvent: (type, ev) => {
      const eventObj = Object.assign({ type, target: el, preventDefault: () => {} }, ev || {});
      (listeners[type] || []).forEach((fn) => fn(eventObj));
    },
    appendChild: (child) => {
      child.parentNode = el;
      children.push(child);
      return child;
    },
    focus: () => {
      mockDocument.activeElement = el;
    },
    closest: (sel) => {
      const cls = sel.replace(/^\./, "");
      let cur = el;
      while (cur) {
        if ((cur.className || "").split(/\s+/).includes(cls) || cur.classList.contains(cls)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    querySelector: (sel) => el._qsMap && el._qsMap[sel] ? el._qsMap[sel] : null,
  };
  Object.defineProperty(el, "innerHTML", {
    get: () => el._innerHTML || "",
    set: (val) => {
      el._innerHTML = val;
      if (val.includes("ai-chat-lightbox-stage")) {
        const stage = createMockElement("div");
        stage.className = "ai-chat-lightbox-stage";
        const img = createMockElement("img");
        img.className = "ai-chat-lightbox-img";
        const btnZoomIn = createMockElement("button");
        const btnZoomOut = createMockElement("button");
        const btnReset = createMockElement("button");
        const btnClose = createMockElement("button");
        el._qsMap = {
          ".ai-chat-lightbox-stage": stage,
          ".ai-chat-lightbox-img": img,
          '[data-lb-action="zoom-in"]': btnZoomIn,
          '[data-lb-action="zoom-out"]': btnZoomOut,
          '[data-lb-action="reset"]': btnReset,
          '[data-lb-action="close"]': btnClose,
        };
      }
    },
  });
  return el;
}

const docListeners = {};
const mockBody = createMockElement("body");
const mockDocument = {
  body: mockBody,
  activeElement: null,
  createElement: createMockElement,
  getElementById: (id) => mockBody.children.find((c) => c.id === id) || null,
  addEventListener: (type, fn) => {
    docListeners[type] = docListeners[type] || [];
    docListeners[type].push(fn);
  },
  dispatchEvent: (type, ev) => {
    const eventObj = Object.assign({ type, preventDefault: () => {} }, ev || {});
    (docListeners[type] || []).forEach((fn) => fn(eventObj));
  },
};

// Extract sanitizeUrl + createDocImageLightbox + getDocImageLightbox from widget.js
const sanitizeStart = widgetSrc.indexOf("function sanitizeUrl(");
const sanitizeEnd = widgetSrc.indexOf("function renderMarkdown(");
const lbStart = widgetSrc.indexOf("var docImageLightbox = null;");
const lbEnd = widgetSrc.indexOf("// 4. DOM handles");
assert(sanitizeStart !== -1 && sanitizeEnd > sanitizeStart, "Could not locate sanitizeUrl");
assert(lbStart !== -1 && lbEnd > lbStart, "Could not locate createDocImageLightbox");

const sandbox = { document: mockDocument, Math };
vm.createContext(sandbox);
vm.runInContext(widgetSrc.slice(sanitizeStart, sanitizeEnd) + "\n" + widgetSrc.slice(lbStart, lbEnd), sandbox);

const lb = sandbox.getDocImageLightbox();
const overlay = lb.overlay;
const stage = overlay.querySelector(".ai-chat-lightbox-stage");
const lbImg = overlay.querySelector(".ai-chat-lightbox-img");
const btnZoomIn = overlay.querySelector('[data-lb-action="zoom-in"]');
const btnZoomOut = overlay.querySelector('[data-lb-action="zoom-out"]');
const btnReset = overlay.querySelector('[data-lb-action="reset"]');
const btnClose = overlay.querySelector('[data-lb-action="close"]');

// Simulate event delegation on messagesBox exactly as widget.js wires it
const messagesBox = createMockElement("div");
messagesBox.addEventListener("click", function (e) {
  const target = e.target;
  if (!target || target.tagName !== "IMG") return;
  const inDocImages =
    (typeof target.closest === "function" &&
      (target.closest(".ai-chat-doc-images") || target.closest(".ai-chat-doc-img-wrap"))) ||
    (target.className && target.className.indexOf("ai-chat-doc-image") !== -1);
  if (!inDocImages) return;
  sandbox.getDocImageLightbox().open(target.getAttribute("src") || "", target.getAttribute("alt") || "Documentation screenshot");
});

function makeDocImage(url, alt) {
  const box = createMockElement("div");
  box.className = "ai-chat-doc-images";
  const img = createMockElement("img");
  img.className = "ai-chat-doc-image";
  img.setAttribute("src", url);
  img.setAttribute("alt", alt);
  box.appendChild(img);
  messagesBox.appendChild(box);
  return img;
}

let passed = 0;
function test(name, fn) {
  fn();
  passed += 1;
  console.log("PASS:", name);
}

const URL1 = "https://docs.xylusthemes.com/wp-content/uploads/2020/05/iee_auto_assign_category-1024x383.png";
const URL2 = "https://docs.xylusthemes.com/wp-content/uploads/2020/05/field_mapping.png";

test("01_02_click_doc_image_opens_lightbox_with_correct_url", () => {
  const img1 = makeDocImage(URL1, "Eventbrite categories");
  messagesBox.dispatchEvent("click", { target: img1 });
  const st = lb.getState();
  assert.strictEqual(st.isOpen, true);
  assert.strictEqual(st.src, URL1);
  assert.strictEqual(st.alt, "Eventbrite categories");
  assert.strictEqual(overlay.getAttribute("aria-hidden"), "false");
  assert.strictEqual(mockBody.style.overflow, "hidden");
});

test("03_multiple_images_open_independently", () => {
  const img2 = makeDocImage(URL2, "Field mapping");
  messagesBox.dispatchEvent("click", { target: img2 });
  assert.strictEqual(lb.getState().src, URL2);
  assert.strictEqual(lb.getState().alt, "Field mapping");
});

test("04_05_06_07_zoom_in_out_reset_and_max_limit", () => {
  btnZoomIn.dispatchEvent("click");
  assert.strictEqual(lb.getState().scale, 1.5);
  btnZoomIn.dispatchEvent("click");
  assert.strictEqual(lb.getState().scale, 2);
  btnZoomOut.dispatchEvent("click");
  assert.strictEqual(lb.getState().scale, 1.5);
  // Enforce max zoom (4x)
  for (let i = 0; i < 10; i++) btnZoomIn.dispatchEvent("click");
  assert.strictEqual(lb.getState().scale, 4);
  // Reset restores 1x
  btnReset.dispatchEvent("click");
  assert.strictEqual(lb.getState().scale, 1);
  // Prevent zooming out below 1x
  btnZoomOut.dispatchEvent("click");
  assert.strictEqual(lb.getState().scale, 1);
});

test("08_close_button_closes_lightbox", () => {
  btnClose.dispatchEvent("click");
  assert.strictEqual(lb.getState().isOpen, false);
  assert.strictEqual(overlay.getAttribute("aria-hidden"), "true");
  assert.strictEqual(mockBody.style.overflow, "");
});

test("09_10_backdrop_closes_but_image_click_does_not", () => {
  lb.open(URL1, "Test");
  // Clicking the image itself does NOT close
  overlay.dispatchEvent("click", { target: lbImg });
  assert.strictEqual(lb.getState().isOpen, true);
  // Clicking backdrop (stage or overlay) DOES close
  overlay.dispatchEvent("click", { target: stage });
  assert.strictEqual(lb.getState().isOpen, false);
});

test("11_escape_key_closes_lightbox", () => {
  lb.open(URL1, "Test");
  mockDocument.dispatchEvent("keydown", { key: "Escape" });
  assert.strictEqual(lb.getState().isOpen, false);
});

test("12_13_dynamically_inserted_and_history_images_work", () => {
  // Dynamically added after initialization (same DOM structure as restoreHistory)
  const dynImg = makeDocImage(URL2, "Restored history screenshot");
  messagesBox.dispatchEvent("click", { target: dynImg });
  assert.strictEqual(lb.getState().isOpen, true);
  assert.strictEqual(lb.getState().src, URL2);
  lb.close();
});

test("14_invalid_image_urls_rejected", () => {
  assert.strictEqual(lb.open("javascript:alert(1)", "XSS"), false);
  assert.strictEqual(lb.getState().isOpen, false);
  assert.strictEqual(lb.open("data:image/svg+xml,<svg/>", "Data URI"), false);
  assert.strictEqual(lb.getState().isOpen, false);
  assert.strictEqual(lb.open("", "Empty"), false);
  assert.strictEqual(lb.getState().isOpen, false);
});

test("15_existing_doc_images_and_css_preserved", () => {
  assert(widgetSrc.includes("ai-chat-doc-images"), "Existing .ai-chat-doc-images rendering preserved");
  assert(widgetSrc.includes("docImages: msg.doc_images || []"), "History doc_images wiring preserved");
  assert(styleSrc.includes("object-fit: contain"), "Lightbox object-fit: contain present");
  assert(styleSrc.includes("rgba(0, 0, 0, 0.9)"), "90% dark backdrop present");
  assert(styleSrc.includes("z-index: 2147483647"), "High z-index overlay present");
});

console.log(`\nALL ${passed} LIGHTBOX REGRESSION TESTS PASSED.`);
