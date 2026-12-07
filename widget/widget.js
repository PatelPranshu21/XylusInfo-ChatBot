(function () {
  "use strict";

  // Prevent duplicate initialization only when already mounted or awaiting DOMContentLoaded
  if (
    (window.__AI_CHATBOT_WIDGET_LOADED__ && document.getElementById("ai-chatbot-widget-root")) ||
    window.__AI_CHATBOT_WIDGET_MOUNT_PENDING__
  ) {
    return;
  }

  // 1. Locate the active script element to read data attributes
  var currentScript =
    document.currentScript ||
    (function () {
      var scripts = document.getElementsByTagName("script");
      for (var i = scripts.length - 1; i >= 0; i--) {
        if (scripts[i].getAttribute("data-website-id")) {
          return scripts[i];
        }
      }
      return scripts[scripts.length - 1];
    })();

  var publicWebsiteId = currentScript
    ? currentScript.getAttribute("data-website-id")
    : null;

  if (!publicWebsiteId) {
    console.error(
      "[AI Chatbot Widget] Missing required 'data-website-id' attribute on widget script tag."
    );
    return;
  }

  // Derive backend base URL from data-api-base attribute or script source location
  var backendUrl = (function () {
    var explicitApi = currentScript ? currentScript.getAttribute("data-api-base") : "";
    if (explicitApi) {
      return explicitApi.replace(/\/+$/, "");
    }
    var src = currentScript ? currentScript.getAttribute("src") : "";
    if (src && (src.indexOf("http://") === 0 || src.indexOf("https://") === 0)) {
      var parser = document.createElement("a");
      parser.href = src;
      return parser.protocol + "//" + parser.host;
    }
    if (window.location.origin && window.location.origin !== "null" && window.location.origin.indexOf("http") === 0) {
      return window.location.origin;
    }
    return "http://localhost:8001";
  })();

  // 2. Ensure CSS stylesheet is injected safely with version/cache-buster
  function injectStylesheet() {
    var styleId = "ai-chatbot-widget-styles";
    var existingLink = document.getElementById(styleId);
    var cssVersion = "20261207_premium_ui_v12";
    var cssUrl = backendUrl + "/widget/style.css?v=" + cssVersion;
    var styleTarget = document.head || document.documentElement;
    if (!existingLink) {
      if (!styleTarget) return;
      var link = document.createElement("link");
      link.id = styleId;
      link.rel = "stylesheet";
      link.type = "text/css";
      link.href = cssUrl;
      styleTarget.appendChild(link);
    } else if (!existingLink.href || existingLink.href.indexOf(cssVersion) === -1) {
      existingLink.href = cssUrl;
    }
  }
  injectStylesheet();

  // 3. State management & persistent browser visitor identity
  var storageKey = "ai_chat_sess_" + publicWebsiteId;
  var visitorKey = "ai_chat_vid_" + publicWebsiteId;
  var emailKey = "ai_chat_email_" + publicWebsiteId;

  function generateSecureVisitorId() {
    var cryptoObj = (typeof window !== "undefined" && (window.crypto || window.msCrypto)) || null;
    if (cryptoObj && typeof cryptoObj.randomUUID === "function") {
      return "vis_" + cryptoObj.randomUUID().replace(/-/g, "");
    }
    if (cryptoObj && typeof cryptoObj.getRandomValues === "function") {
      var bytes = new Uint8Array(16);
      cryptoObj.getRandomValues(bytes);
      var hex = "";
      for (var i = 0; i < bytes.length; i++) {
        hex += (bytes[i] < 16 ? "0" : "") + bytes[i].toString(16);
      }
      return "vis_" + hex;
    }
    throw new Error("Cryptographically secure random generator unavailable.");
  }

  function getOrCreateVisitorId() {
    try {
      var existing = localStorage.getItem(visitorKey);
      if (existing) return existing;
      var generated = generateSecureVisitorId();
      localStorage.setItem(visitorKey, generated);
      return generated;
    } catch (e) {
      return generateSecureVisitorId();
    }
  }

  function getSavedEmail() {
    try {
      return localStorage.getItem(emailKey) || "";
    } catch (e) {
      return "";
    }
  }

  function saveEmail(email) {
    try {
      if (email) localStorage.setItem(emailKey, email);
    } catch (e) {}
  }

  var ALLOWED_EMAIL_DOMAINS = [
    "gmail.com",
    "yahoo.com",
    "yahoo.in",
    "hotmail.com",
    "hotmail.co.uk",
  ];
  var UNSUPPORTED_EMAIL_PROVIDER_MSG = "Please use a Gmail, Yahoo, or Hotmail email address.";

  function isValidEmail(email) {
    var cleaned = (email || "").trim();
    if (!cleaned || cleaned.indexOf("..") !== -1) return false;
    if (!/^[a-zA-Z0-9](?:[a-zA-Z0-9._%+-]{0,62}[a-zA-Z0-9])?@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$/.test(cleaned)) {
      return false;
    }
    var domain = cleaned.split("@")[1].toLowerCase();
    return ALLOWED_EMAIL_DOMAINS.indexOf(domain) !== -1;
  }

  var VIEWS = {
    EMAIL_ENTRY: "EMAIL_ENTRY",
    HOME: "HOME",
    CHAT: "CHAT",
    HISTORY: "HISTORY",
    SEARCH: "SEARCH",
    CHANGE_EMAIL: "CHANGE_EMAIL",
  };

  var state = {
    isOpen: false,
    activeView: VIEWS.EMAIL_ENTRY,
    isStartingConversation: false,
    sessionToken: null,
    sessionId: null,
    visitorId: getOrCreateVisitorId(),
    visitorEmail: getSavedEmail(),
    websiteName: "AI Assistant",
    widgetTitle: "AI Assistant",
    welcomeMessage: "Hi there! Welcome. How can we help you today?",
    primaryColor: "#279BD7",
    position: "right",
    supportUrl: null,
    isLoading: false,
  };

  function escapeHtml(str) {
    if (!str) return "";
    return str
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function sanitizeUrl(url) {
    if (!url) return "#";
    var clean = url.trim();
    if (/^(https?:\/\/|mailto:|\/)/i.test(clean)) {
      return clean;
    }
    return "#";
  }

  // Robust sanitization function to strip all source/citation artifacts from assistant text
  function cleanSourceArtifacts(rawText) {
    if (!rawText) return "";

    var lines = rawText.split("\n");
    var cleanedLines = [];

    for (var i = 0; i < lines.length; i++) {
      var line = lines[i];
      var trimmed = line.trim();

      // 1. Strip standalone source citation lines/paragraphs:
      // Examples:
      // *Sources: “Instant Admin Alerts”...*【Excerpt 3】
      // *Source: "Target Event Plugin" description*
      // Source: courses.pdf, Page 1
      // Sources: Shortcodes Quick Reference
      // [Source: My Submissions | Xylus...]
      if (
        /^(\*|_)?\s*(?:source|sources)\s*:\s*.+/i.test(trimmed) ||
        /^\[(?:source|sources|excerpt|doc(?:ument)?)\s*[:\d][^\]]*\]\s*$/i.test(trimmed) ||
        /^【(?:source|sources|excerpt|doc(?:ument)?)[^】]*】\s*$/i.test(trimmed) ||
        /^(\*|_)?\s*source\s*:\s*same as above\.?\s*(\*|_)?$/i.test(trimmed)
      ) {
        continue;
      }

      // 2. Clean inline citation markers:
      // Examples:
      // [Source: courses.pdf, Page 1]
      // [Source: Excerpt 1]
      // [Source: Excerpt 1, 3]
      // 【Source: ...】
      // 【Excerpt 1】【Excerpt 2】
      // [Excerpt 3]
      // [Doc 1]
      line = line
        .replace(/\[(?:source|sources|excerpt|doc(?:ument)?)\s*[:\d][^\]]*\]/gi, "")
        .replace(/\[source:\s*[^\]]+\]/gi, "")
        .replace(/【(?:source|sources|excerpt|doc(?:ument)?)[^】]*】/gi, "")
        .replace(/\[excerpt\s*\d+[^\]]*\]/gi, "");

      // 3. Clean source-only table rows or cells
      // E.g. | Feature | *Source: same as above.* |
      if (line.indexOf("|") !== -1) {
        var cells = line.split("|");
        var hasSourceOnly = false;
        var newCells = cells.map(function (c) {
          var cTrim = c.trim();
          // If cell only contains citation reference
          if (/^(\*|_)?\s*(?:source|sources)\s*:\s*.+(\*|_)?$/i.test(cTrim)) {
            hasSourceOnly = true;
            return " ";
          }
          return c;
        });
        // If entire row was purely citations, omit row
        var nonEmpties = newCells.slice(1, -1).filter(function (c) {
          return c.trim().length > 0;
        });
        if (cells.length > 2 && nonEmpties.length === 0) {
          continue;
        }
        line = newCells.join("|");
      }

      cleanedLines.push(line);
    }

    return cleanedLines.join("\n");
  }

  // Lightweight, robust, XSS-safe Markdown parser designed for chatbot message bubbles
  function renderMarkdown(text) {
    if (!text) return "";

    // 0. Clean all source/citation artifacts prior to parsing
    var sanitizedText = cleanSourceArtifacts(text);

    // 1. Extract and preserve fenced code blocks before escaping
    var codeBlocks = [];
    var processed = sanitizedText.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, function (match, lang, code) {
      var id = "___CODE_BLOCK_" + codeBlocks.length + "___";
      codeBlocks.push(
        '<pre class="ai-chat-pre"><code>' + escapeHtml(code.trim()) + "</code></pre>"
      );
      return id;
    });

    // 2. Escape remaining text to guarantee XSS prevention
    processed = escapeHtml(processed);

    // 3. Inline code
    processed = processed.replace(/`([^`]+)`/g, '<code class="ai-chat-code">$1</code>');

    // 4. Bold and Italic formatting
    processed = processed.replace(/\*\*\*([^*]+)\*\*\*/g, "<strong><em>$1</em></strong>");
    processed = processed.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    processed = processed.replace(/__([^_]+)__/g, "<strong>$1</strong>");
    processed = processed.replace(/(^|[^\*])\*([^\*]+)\*([^\*]|$)/g, "$1<em>$2</em>$3");

    // 4.5. Safe Markdown documentation images ![alt](url) -> punctuation-safe placeholders after bold/italic and before autolinker
    var imagePlaceholders = [];
    processed = processed.replace(/!\[([^\]]*)\]\((https?:\/\/[^\s)]+)\)/g, function (match, altText, imgUrl) {
      var safeImg = sanitizeUrl(imgUrl);
      if (!safeImg || safeImg === "#") return "";
      var safeAlt = altText || "Documentation screenshot";
      var id = "@@IMGTOKEN" + imagePlaceholders.length + "@@";
      imagePlaceholders.push(
        '<div class="ai-chat-doc-img-wrap" style="margin:8px 0;">' +
        '<img src="' + safeImg + '" alt="' + safeAlt + '" loading="lazy" ' +
        'style="max-width:100%;max-height:280px;border-radius:8px;object-fit:contain;border:1px solid #e2e8f0;display:block;" />' +
        "</div>"
      );
      return id;
    });

    // 5. Safe Markdown links: [title](url) -> preserve with placeholders so autolinker doesn't double-wrap
    var linkPlaceholders = [];
    processed = processed.replace(/\[([^\]]+)\]\(([^)]+)\)/g, function (match, title, href) {
      var safeHref = sanitizeUrl(href);
      var id = "___LINK_TOKEN_" + linkPlaceholders.length + "___";
      linkPlaceholders.push(
        '<a href="' + safeHref + '" target="_blank" rel="noopener noreferrer" class="ai-chat-link">' + title + "</a>"
      );
      return id;
    });

    // 5b. Autolink plain http/https URLs (excluding trailing punctuation and inline code)
    processed = processed.replace(/(<code class="ai-chat-code">[\s\S]*?<\/code>)|(https?:\/\/[^\s<>"']+)/gi, function (match, codeSpan, rawUrl) {
      if (codeSpan) return codeSpan;
      var trailing = "";
      var url = rawUrl;
      while (/[.,;:!?)\]]$/.test(url)) {
        trailing = url.slice(-1) + trailing;
        url = url.slice(0, -1);
      }
      var safeHref = sanitizeUrl(url);
      if (safeHref === "#") return rawUrl;
      return '<a href="' + safeHref + '" target="_blank" rel="noopener noreferrer" class="ai-chat-link">' + url + "</a>" + trailing;
    });

    // Restore Markdown link placeholders
    linkPlaceholders.forEach(function (anchorHtml, idx) {
      processed = processed.replace("___LINK_TOKEN_" + idx + "___", anchorHtml);
    });

    // Restore Markdown documentation image placeholders (protected from bold/italic and autolinker)
    imagePlaceholders.forEach(function (imgHtml, idx) {
      processed = processed.replace("@@IMGTOKEN" + idx + "@@", imgHtml);
    });

    // 6. Split text into logical lines for block-level processing
    var rawLines = processed.split("\n");
    var isDocImageLine = function (lineStr) {
      var s = (lineStr || "").trim();
      return /^<div class="ai-chat-doc-img-wrap"[^>]*><img\b[^>]*\/?><\/div>$/i.test(s) || /^<img\b[^>]*\/?>$/i.test(s);
    };
    var stripInlineEmphasisTags = function (lineStr) {
      return (lineStr || "")
        .replace(/<\/?(?:strong|em|b|i)\b[^>]*>/gi, "")
        .trim();
    };
    var isStandaloneImageIntroLabel = function (lineStr) {
      var plain = stripInlineEmphasisTags(lineStr);
      return /^(?:visual\s+aid|documentation\s+screenshot|screenshot|reference\s+image|example\s+screenshot|image\s+reference)(?:\s*\([^()\n]{1,80}\))?\s*:?\s*$/i.test(plain);
    };
    var isStandaloneParentheticalCaption = function (lineStr) {
      var plain = stripInlineEmphasisTags(lineStr);
      return /^\([^()\n]{2,140}\)\.?$/.test(plain);
    };
    var lines = [];
    for (var ri = 0; ri < rawLines.length; ri++) {
      var curTrim = rawLines[ri].trim();
      if (curTrim && isStandaloneImageIntroLabel(curTrim)) {
        var nextIdx = ri + 1;
        while (nextIdx < rawLines.length && !rawLines[nextIdx].trim()) nextIdx++;
        if (nextIdx < rawLines.length && isDocImageLine(rawLines[nextIdx])) {
          continue;
        }
      }
      if (curTrim && isStandaloneParentheticalCaption(curTrim)) {
        var prevIdx = lines.length - 1;
        while (prevIdx >= 0 && !lines[prevIdx].trim()) prevIdx--;
        if (prevIdx >= 0 && isDocImageLine(lines[prevIdx])) {
          continue;
        }
      }
      lines.push(rawLines[ri]);
    }

    var htmlOut = [];
    var listStack = []; // track active list levels: array of objects { type: "ul"|"ol", indent: number }
    var inTable = false;
    var tableHeaderDone = false;

    function closeAllLists() {
      while (listStack.length > 0) {
        var top = listStack.pop();
        htmlOut.push("</" + top.type + ">");
      }
    }

    function openListTag(type, indent, startNum) {
      var cls = "ai-chat-" + type + (indent > 0 ? " ai-chat-nested" : "");
      var startAttr = type === "ol" && startNum && startNum > 1 ? ' start="' + startNum + '"' : "";
      htmlOut.push("<" + type + ' class="' + cls + '"' + startAttr + ">");
      listStack.push({ type: type, indent: indent });
    }

    function syncListLevel(type, indent, startNum) {
      // If stack has deeper items, close them
      while (listStack.length > 0 && listStack[listStack.length - 1].indent > indent) {
        var popped = listStack.pop();
        htmlOut.push("</" + popped.type + ">");
      }
      // If at same level but different type, close and reopen
      if (listStack.length > 0 && listStack[listStack.length - 1].indent === indent) {
        if (listStack[listStack.length - 1].type !== type) {
          var replaced = listStack.pop();
          htmlOut.push("</" + replaced.type + ">");
          openListTag(type, indent, startNum);
        }
      } else {
        // New or nested list level
        openListTag(type, indent, startNum);
      }
    }

    for (var i = 0; i < lines.length; i++) {
      var rawLine = lines[i];
      var trimmed = rawLine.trim();

      // Check for horizontal rule (--- or ***)
      if (/^(\-{3,}|\*{3,})$/.test(trimmed)) {
        closeAllLists();
        if (inTable) { htmlOut.push("</tbody></table></div>"); inTable = false; tableHeaderDone = false; }
        htmlOut.push('<hr class="ai-chat-hr"/>');
        continue;
      }

      // Check for Markdown table rows: | col1 | col2 |
      if (trimmed.indexOf("|") !== -1 && /^\|(.+)\|$/.test(trimmed)) {
        closeAllLists();

        // Table delimiter row: |---|---|
        if (/^\|[\s\-:|]+\|$/.test(trimmed)) {
          tableHeaderDone = true;
          continue;
        }

        var cells = trimmed.split("|").slice(1, -1);
        if (!inTable) {
          inTable = true;
          tableHeaderDone = false;
          htmlOut.push('<div class="ai-chat-table-wrapper"><table class="ai-chat-table"><thead><tr>');
          cells.forEach(function (c) {
            htmlOut.push("<th>" + c.trim() + "</th>");
          });
          htmlOut.push("</tr></thead><tbody>");
        } else {
          htmlOut.push("<tr>");
          cells.forEach(function (c) {
            htmlOut.push("<td>" + c.trim() + "</td>");
          });
          htmlOut.push("</tr>");
        }
        continue;
      } else if (inTable) {
        htmlOut.push("</tbody></table></div>");
        inTable = false;
        tableHeaderDone = false;
      }

      // Check for headings: # H1, ## H2, ### H3, #### H4
      var headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (headingMatch) {
        closeAllLists();
        var level = headingMatch[1].length;
        var tag = "h" + Math.min(4, Math.max(1, level));
        htmlOut.push("<" + tag + ' class="ai-chat-heading ai-chat-' + tag + '">' + headingMatch[2] + "</" + tag + ">");
        continue;
      }

      // Check for blockquote: > Quote
      var bqMatch = trimmed.match(/^&gt;\s+(.+)$/);
      if (bqMatch) {
        closeAllLists();
        htmlOut.push('<blockquote class="ai-chat-blockquote">' + bqMatch[1] + "</blockquote>");
        continue;
      }

      // Check for list items (supporting indentation for nested lists)
      var leadingSpaces = (rawLine.match(/^(\s*)/) || ["", ""])[1].length;
      var indentLevel = leadingSpaces >= 4 ? 2 : leadingSpaces >= 2 ? 1 : 0;

      // Check for unordered list item: - Item or * Item
      var ulMatch = trimmed.match(/^[-*]\s+(.+)$/);
      if (ulMatch) {
        syncListLevel("ul", indentLevel);
        htmlOut.push('<li class="ai-chat-li">' + ulMatch[1] + "</li>");
        continue;
      }

      // Check for ordered list item: 1. Item
      var olMatch = trimmed.match(/^(\d+)\.\s+(.+)$/);
      if (olMatch) {
        syncListLevel("ol", indentLevel, parseInt(olMatch[1], 10));
        htmlOut.push('<li class="ai-chat-li">' + olMatch[2] + "</li>");
        continue;
      }

      // Empty blank line: preserve open list if next non-empty line continues the list
      if (!trimmed) {
        if (listStack.length > 0) {
          var lookIdx = i + 1;
          while (lookIdx < lines.length && !lines[lookIdx].trim()) lookIdx++;
          if (lookIdx < lines.length) {
            var nextRaw = lines[lookIdx];
            var nextTrim = nextRaw.trim();
            var nextLeading = (nextRaw.match(/^(\s*)/) || ["", ""])[1].length;
            if (/^(\d+)\.\s+/.test(nextTrim) || /^[-*]\s+/.test(nextTrim) || nextLeading >= 2) {
              continue;
            }
          }
        }
        closeAllLists();
        continue;
      }

      // Wrapped/indented continuation line inside an active list item
      if (
        listStack.length > 0 &&
        leadingSpaces >= 2 &&
        htmlOut.length > 0 &&
        htmlOut[htmlOut.length - 1].slice(-5) === "</li>"
      ) {
        htmlOut[htmlOut.length - 1] =
          htmlOut[htmlOut.length - 1].slice(0, -5) + "<br/>" + trimmed + "</li>";
        continue;
      }

      // Standard paragraph line
      closeAllLists();
      htmlOut.push('<p class="ai-chat-p">' + trimmed + "</p>");
    }

    closeAllLists();
    if (inTable) { htmlOut.push("</tbody></table></div>"); }

    var resultHtml = htmlOut.join("");

    // Restore preserved code blocks
    codeBlocks.forEach(function (block, idx) {
      resultHtml = resultHtml.replace("___CODE_BLOCK_" + idx + "___", block);
    });

    return resultHtml;
  }

  function formatMessageText(text) {
    if (!text) return "";
    return renderMarkdown(text);
  }

  // 3.5 Reusable Documentation Image Lightbox (Click-to-Zoom, Pan, Pinch, Keyboard Escape)
  var docImageLightbox = null;

  function createDocImageLightbox() {
    var MIN_ZOOM = 1;
    var MAX_ZOOM = 4;
    var ZOOM_STEP = 0.5;
    var lbState = {
      isOpen: false,
      scale: 1,
      translateX: 0,
      translateY: 0,
      isDragging: false,
      dragStartX: 0,
      dragStartY: 0,
      pinchStartDist: 0,
      pinchStartScale: 1,
      prevBodyOverflow: "",
      lastFocusedEl: null,
    };

    var overlay = document.getElementById("ai-chat-lightbox-overlay");
    if (!overlay) {
      overlay = document.createElement("div");
      overlay.id = "ai-chat-lightbox-overlay";
      overlay.className = "ai-chat-lightbox-overlay";
      overlay.setAttribute("role", "dialog");
      overlay.setAttribute("aria-modal", "true");
      overlay.setAttribute("aria-label", "Documentation image preview");
      overlay.setAttribute("aria-hidden", "true");
      overlay.innerHTML = [
        '<div class="ai-chat-lightbox-toolbar">',
        '  <button type="button" class="ai-chat-lightbox-btn" data-lb-action="zoom-out" aria-label="Zoom out" title="Zoom out">&minus;</button>',
        '  <button type="button" class="ai-chat-lightbox-btn ai-chat-lightbox-btn-reset" data-lb-action="reset" aria-label="Reset zoom" title="Reset zoom">100%</button>',
        '  <button type="button" class="ai-chat-lightbox-btn" data-lb-action="zoom-in" aria-label="Zoom in" title="Zoom in">+</button>',
        '  <button type="button" class="ai-chat-lightbox-btn" data-lb-action="close" aria-label="Close image preview" title="Close">&times;</button>',
        "</div>",
        '<div class="ai-chat-lightbox-stage">',
        '  <img class="ai-chat-lightbox-img" alt="Documentation screenshot" draggable="false" />',
        "</div>",
      ].join("");
      document.body.appendChild(overlay);
    }

    var stage = overlay.querySelector(".ai-chat-lightbox-stage");
    var lbImg = overlay.querySelector(".ai-chat-lightbox-img");
    var btnZoomIn = overlay.querySelector('[data-lb-action="zoom-in"]');
    var btnZoomOut = overlay.querySelector('[data-lb-action="zoom-out"]');
    var btnReset = overlay.querySelector('[data-lb-action="reset"]');
    var btnClose = overlay.querySelector('[data-lb-action="close"]');

    function applyTransform() {
      if (!lbImg) return;
      if (lbState.scale <= MIN_ZOOM) {
        lbState.scale = MIN_ZOOM;
        lbState.translateX = 0;
        lbState.translateY = 0;
        lbImg.classList.remove("zoomed");
      } else {
        lbImg.classList.add("zoomed");
      }
      lbImg.style.transform =
        "translate3d(" +
        lbState.translateX +
        "px, " +
        lbState.translateY +
        "px, 0) scale(" +
        lbState.scale +
        ")";
      if (btnReset) {
        btnReset.textContent = Math.round(lbState.scale * 100) + "%";
      }
    }

    function setZoom(nextScale) {
      var clamped = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.round(nextScale * 100) / 100));
      lbState.scale = clamped;
      applyTransform();
      return lbState.scale;
    }

    function zoomIn() {
      return setZoom(lbState.scale + ZOOM_STEP);
    }

    function zoomOut() {
      return setZoom(lbState.scale - ZOOM_STEP);
    }

    function resetZoom() {
      lbState.scale = MIN_ZOOM;
      lbState.translateX = 0;
      lbState.translateY = 0;
      applyTransform();
      return lbState.scale;
    }

    function open(rawUrl, altText) {
      var safeUrl = sanitizeUrl(rawUrl);
      if (!safeUrl || !/^https?:\/\//i.test(safeUrl)) {
        return false;
      }
      if (!lbState.isOpen) {
        lbState.lastFocusedEl = document.activeElement || null;
        lbState.prevBodyOverflow = document.body.style.overflow || "";
        document.body.style.overflow = "hidden";
      }
      lbImg.src = safeUrl;
      lbImg.alt = (altText || "Documentation screenshot").trim();
      resetZoom();
      lbState.isOpen = true;
      overlay.classList.add("open");
      overlay.setAttribute("aria-hidden", "false");
      if (btnClose && typeof btnClose.focus === "function") {
        btnClose.focus();
      }
      return true;
    }

    function close() {
      if (!lbState.isOpen) return;
      lbState.isOpen = false;
      lbState.isDragging = false;
      lbImg.classList.remove("dragging");
      overlay.classList.remove("open");
      overlay.setAttribute("aria-hidden", "true");
      document.body.style.overflow = lbState.prevBodyOverflow;
      resetZoom();
      if (lbState.lastFocusedEl && typeof lbState.lastFocusedEl.focus === "function") {
        try {
          lbState.lastFocusedEl.focus();
        } catch (e) {}
      }
    }

    if (btnZoomIn) btnZoomIn.addEventListener("click", zoomIn);
    if (btnZoomOut) btnZoomOut.addEventListener("click", zoomOut);
    if (btnReset) btnReset.addEventListener("click", resetZoom);
    if (btnClose) btnClose.addEventListener("click", close);

    // Backdrop click closes; clicking the image itself does NOT close
    overlay.addEventListener("click", function (e) {
      if (e.target === overlay || e.target === stage) {
        close();
      }
    });

    // Mouse wheel zoom (prevent page scroll)
    overlay.addEventListener(
      "wheel",
      function (e) {
        if (!lbState.isOpen) return;
        e.preventDefault();
        var delta = e.deltaY < 0 ? 0.25 : -0.25;
        setZoom(lbState.scale + delta);
      },
      { passive: false }
    );

    // Drag to pan when zoomed in (mouse)
    lbImg.addEventListener("mousedown", function (e) {
      if (!lbState.isOpen || lbState.scale <= MIN_ZOOM) return;
      e.preventDefault();
      lbState.isDragging = true;
      lbState.dragStartX = e.clientX - lbState.translateX;
      lbState.dragStartY = e.clientY - lbState.translateY;
      lbImg.classList.add("dragging");
    });

    document.addEventListener("mousemove", function (e) {
      if (!lbState.isDragging) return;
      lbState.translateX = e.clientX - lbState.dragStartX;
      lbState.translateY = e.clientY - lbState.dragStartY;
      applyTransform();
    });

    document.addEventListener("mouseup", function () {
      if (!lbState.isDragging) return;
      lbState.isDragging = false;
      lbImg.classList.remove("dragging");
    });

    // Touch pinch-to-zoom and single-finger pan when zoomed
    function getTouchDistance(touches) {
      var dx = touches[0].clientX - touches[1].clientX;
      var dy = touches[0].clientY - touches[1].clientY;
      return Math.sqrt(dx * dx + dy * dy);
    }

    stage.addEventListener(
      "touchstart",
      function (e) {
        if (!lbState.isOpen) return;
        if (e.touches.length === 2) {
          lbState.isDragging = false;
          lbState.pinchStartDist = getTouchDistance(e.touches);
          lbState.pinchStartScale = lbState.scale;
        } else if (e.touches.length === 1 && lbState.scale > MIN_ZOOM && e.target === lbImg) {
          lbState.isDragging = true;
          lbState.dragStartX = e.touches[0].clientX - lbState.translateX;
          lbState.dragStartY = e.touches[0].clientY - lbState.translateY;
          lbImg.classList.add("dragging");
        }
      },
      { passive: true }
    );

    stage.addEventListener(
      "touchmove",
      function (e) {
        if (!lbState.isOpen) return;
        if (e.touches.length === 2 && lbState.pinchStartDist > 0) {
          e.preventDefault();
          var dist = getTouchDistance(e.touches);
          setZoom(lbState.pinchStartScale * (dist / lbState.pinchStartDist));
        } else if (e.touches.length === 1 && lbState.isDragging) {
          e.preventDefault();
          lbState.translateX = e.touches[0].clientX - lbState.dragStartX;
          lbState.translateY = e.touches[0].clientY - lbState.dragStartY;
          applyTransform();
        }
      },
      { passive: false }
    );

    stage.addEventListener("touchend", function () {
      lbState.isDragging = false;
      lbState.pinchStartDist = 0;
      lbImg.classList.remove("dragging");
    });

    // Keyboard Escape closes lightbox
    document.addEventListener("keydown", function (e) {
      if (lbState.isOpen && e.key === "Escape") {
        e.preventDefault();
        close();
      }
    });

    return {
      open: open,
      close: close,
      zoomIn: zoomIn,
      zoomOut: zoomOut,
      resetZoom: resetZoom,
      getState: function () {
        return {
          isOpen: lbState.isOpen,
          scale: lbState.scale,
          src: lbImg ? lbImg.src : "",
          alt: lbImg ? lbImg.alt : "",
        };
      },
      overlay: overlay,
    };
  }

  function getDocImageLightbox() {
    if (!docImageLightbox) {
      docImageLightbox = createDocImageLightbox();
    }
    return docImageLightbox;
  }

  // 4. DOM handles (populated inside mountWidget once document.body is ready)
  var root = null;
  var toggleBtn = null;
  var chatWindow = null;
  var closeBtn = null;
  var resetBtn = null;
  var messagesBox = null;
  var inputField = null;
  var sendBtn = null;
  var typingIndicator = null;
  var titleEl = null;

  var chatIconSvg =
    '<svg viewBox="0 0 24 24"><path d="M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm0 14H6l-2 2V4h16v12z"/></svg>';
  var closeIconSvg =
    '<svg viewBox="0 0 24 24"><path d="M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z"/></svg>';
  var resetIconSvg =
    '<svg viewBox="0 0 24 24"><path d="M17.65 6.35C16.2 4.9 14.21 4 12 4c-4.42 0-7.99 3.58-7.99 8s3.57 8 7.99 8c3.73 0 6.84-2.55 7.73-6h-2.08c-.82 2.33-3.04 4-5.65 4-3.31 0-6-2.69-6-6s2.69-6 6-6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35z"/></svg>';
  var sendIconSvg =
    '<svg viewBox="0 0 24 24"><path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z"/></svg>';

  // 5. Apply Theme Settings
  function applyTheme(cfg) {
    if (cfg.widget_title) {
      state.widgetTitle = cfg.widget_title;
      titleEl.textContent = cfg.widget_title;
    }
    if (cfg.welcome_message) {
      state.welcomeMessage = cfg.welcome_message;
    }
    if (cfg.primary_color) {
      var normalizedColor = cfg.primary_color.trim();
      if (normalizedColor.toLowerCase() === "#4f46e5") {
        normalizedColor = "#279BD7";
      }
      state.primaryColor = normalizedColor;
      root.style.setProperty("--ai-chat-primary", normalizedColor);
      root.style.setProperty("--ai-chat-bubble-user", normalizedColor);
    }
    if (cfg.position) {
      state.position = cfg.position;
      root.className = "position-" + cfg.position;
    }
    if (cfg.support_url) {
      state.supportUrl = cfg.support_url;
    }
  }

  function setScrollTopInstant(top) {
    if (!messagesBox) return;
    var max = Math.max(0, messagesBox.scrollHeight - messagesBox.clientHeight);
    messagesBox.scrollTop = Math.max(0, Math.min(top, max));
  }

  function scrollToBottom() {
    if (!messagesBox) return;
    setScrollTopInstant(messagesBox.scrollHeight);
    if (typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(function () {
        setScrollTopInstant(messagesBox.scrollHeight);
      });
    }
  }

  // Position the view at the latest message using unscaled layout coordinates
  // (offsetTop/offsetHeight) so CSS open-transition transforms never distort alignment.
  function computeLatestScrollTop() {
    var msgs = messagesBox.querySelectorAll(".ai-chatbot-msg");
    if (!msgs.length) return 0;
    var last = msgs[msgs.length - 1];
    var bottomTop = messagesBox.scrollHeight;
    if (last.className.indexOf("ai-chatbot-msg-bot") === -1) return bottomTop;

    var paddingTop = parseFloat(window.getComputedStyle(messagesBox).paddingTop) || 0;
    var visibleHeight = messagesBox.clientHeight - paddingTop;
    if (last.offsetHeight <= visibleHeight) return bottomTop;

    // Leave a clean 12px breathing room below the header without exposing the bottom
    // sliver of the previous message bubble (which sits 16px above).
    var topInset = Math.min(paddingTop, 12);
    return Math.max(0, last.offsetTop - topInset);
  }

  function scrollToLatest() {
    if (!messagesBox) return;
    setScrollTopInstant(computeLatestScrollTop());
    // Re-apply after layout settles (fonts, tables, panel open transition).
    if (typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(function () {
        window.requestAnimationFrame(function () {
          setScrollTopInstant(computeLatestScrollTop());
        });
      });
    }
  }

  function formatMessageTimestamp(ts) {
    if (!ts) return "";
    try {
      var d = ts instanceof Date ? ts : new Date(ts);
      if (isNaN(d.getTime())) return "";
      return d.toLocaleTimeString([], {
        hour: "numeric",
        minute: "2-digit",
        hour12: true,
      });
    } catch (e) {
      return "";
    }
  }

  // 6. Append message bubble with clean styling + verified resources/videos/support CTA + timestamp
  function appendMessage(role, text, sources, options) {
    var msgDiv = document.createElement("div");
    msgDiv.className =
      "ai-chatbot-msg " +
      (role === "user" ? "ai-chatbot-msg-user" : "ai-chatbot-msg-bot");

    var bubble = document.createElement("div");
    bubble.className = "ai-chatbot-bubble";
    bubble.innerHTML = formatMessageText(text);

    if (role !== "user" && options) {
      var rawDocImages = Array.isArray(options.docImages) ? options.docImages : [];
      if (rawDocImages.length > 0) {
        var existingImgUrls = {};
        var embeddedImgs = bubble.querySelectorAll("img");
        for (var ei = 0; ei < embeddedImgs.length; ei++) {
          var existingSrc = embeddedImgs[ei].getAttribute("src") || "";
          if (existingSrc) existingImgUrls[existingSrc] = true;
        }
        var imgBox = document.createElement("div");
        imgBox.className = "ai-chat-doc-images";
        imgBox.style.cssText = "margin-top:10px;display:flex;flex-direction:column;gap:8px;";
        var addedCount = 0;
        rawDocImages.forEach(function (imgItem) {
          if (addedCount >= 2 || !imgItem || !imgItem.url) return;
          var safeImgUrl = sanitizeUrl(imgItem.url);
          if (!safeImgUrl || !/^https?:\/\//i.test(safeImgUrl) || existingImgUrls[safeImgUrl]) {
            return;
          }
          existingImgUrls[safeImgUrl] = true;
          var imgEl = document.createElement("img");
          imgEl.className = "ai-chat-doc-image";
          imgEl.src = safeImgUrl;
          imgEl.alt = (imgItem.alt || "Documentation screenshot").trim();
          imgEl.loading = "lazy";
          imgEl.style.cssText =
            "max-width:100%;height:auto;max-height:320px;object-fit:contain;border-radius:8px;display:block;border:1px solid #e5e7eb;";
          imgEl.onerror = function () {
            if (imgEl.parentNode) {
              var parent = imgEl.parentNode;
              parent.removeChild(imgEl);
              if (parent.children.length === 0 && parent.parentNode) {
                parent.parentNode.removeChild(parent);
              }
            }
          };
          imgBox.appendChild(imgEl);
          addedCount += 1;
        });
        if (addedCount > 0) {
          bubble.appendChild(imgBox);
        }
      }

      var docs = options.helpfulResources || [];
      if (docs.length > 0) {
        var docBox = document.createElement("div");
        docBox.className = "ai-chat-resources-box";
        var docLabel = document.createElement("div");
        docLabel.className = "ai-chat-resources-label";
        docLabel.textContent = "Helpful Resources";
        docBox.appendChild(docLabel);
        docs.forEach(function (d) {
          var a = document.createElement("a");
          a.className = "ai-chat-resource-link";
          a.href = sanitizeUrl(d.url);
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          a.textContent = "↗ " + (d.title || "Official Documentation");
          docBox.appendChild(a);
        });
        bubble.appendChild(docBox);
      }

      var videos = options.youtubeVideos || [];
      if (videos.length > 0) {
        var vidBox = document.createElement("div");
        vidBox.className = "ai-chat-resources-box";
        var vidLabel = document.createElement("div");
        vidLabel.className = "ai-chat-resources-label";
        vidLabel.textContent = "Helpful Video";
        vidBox.appendChild(vidLabel);
        videos.forEach(function (v) {
          var a = document.createElement("a");
          a.className = "ai-chat-resource-link";
          a.href = sanitizeUrl(v.url);
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          var label = v.source === "Official Tutorial" ? "Official Tutorial" : "Related Video";
          a.textContent = "▶ " + (v.title || "Watch Video") + " (" + label + ")";
          vidBox.appendChild(a);
        });
        bubble.appendChild(vidBox);
      }

      var supportHref = options.supportUrl || state.supportUrl;
      if (options.showSupportCta && supportHref) {
        var sBtn = document.createElement("a");
        sBtn.className = "ai-chat-support-btn";
        sBtn.href = sanitizeUrl(supportHref);
        sBtn.target = "_blank";
        sBtn.rel = "noopener noreferrer";
        sBtn.textContent = "Contact Support";
        bubble.appendChild(sBtn);
      }

      if (options.showSupportForm) {
        bubble.appendChild(createInlineSupportForm(options.detectedPlugin || ""));
      }
    }

    msgDiv.appendChild(bubble);

    var rawTs = options && options.createdAt !== undefined ? options.createdAt : null;
    var formattedTs = formatMessageTimestamp(rawTs);
    if (formattedTs) {
      var tsEl = document.createElement("div");
      tsEl.className = "ai-chatbot-timestamp";
      tsEl.textContent = formattedTs;
      msgDiv.appendChild(tsEl);
    }

    messagesBox.appendChild(msgDiv);
    if (options && options.skipScroll) return;
    if (role === "user") {
      scrollToBottom();
    } else {
      scrollToLatest();
    }
  }

  function setTyping(active) {
    state.isLoading = active;
    sendBtn.disabled = active;
    inputField.disabled = active;
    if (active) {
      typingIndicator.classList.add("active");
      messagesBox.appendChild(typingIndicator);
      scrollToBottom();
    } else {
      typingIndicator.classList.remove("active");
    }
  }

  // 7. API Communication
  var historyLoaded = false;
  var isRestoringHistory = false;
  var inactivityTimerId = null;
  var INACTIVITY_MS = 180000; // 3 minutes

  var SUPPORT_PLUGIN_OPTIONS = [
    "General Support / Unknown Plugin",
    "WP Event Aggregator",
    "Import Facebook Events",
    "Import Eventbrite Events",
    "Import Meetup Events",
    "WP Smart Import",
    "WP Smart Import Pro",
    "WP Bulk Delete",
    "Xylus Frontend Event Submission",
    "XT Facebook Events",
    "XT Feed For LinkedIn",
    "XT Feed For LinkedIn Pro",
    "Easy Events Calendar",
    "Event Directory",
    "Event Schema",
    "Import Listing Pro Addon",
    "Wpea Acf Events Addon",
    "Wpea Ticketmaster Addon",
    "Wpea Wilcity Events Addon",
    "Wpea Ait Events Addon",
    "Wpea Modern Events Calendar Addon",
    "Wpea Wp Event Manager Addon",
    "Wpea Woocommerce Events Manager Addon",
    "Wpea Events Calendar Wd Addon",
    "Wpea Eventchamp Addon",
    "Wpea Listeo Addon",
    "Wpea My Listing Addon",
    "Wpea Meup Events Addon",
    "Wpea Geodirectory Events Addon",
  ];

  function sendSessionEvent(eventType) {
    if (!state.sessionToken) return;
    try {
      fetch(backendUrl + "/api/chat/session-event", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        keepalive: true,
        body: JSON.stringify({
          session_token: state.sessionToken,
          event_type: eventType,
        }),
      }).catch(function () {});
    } catch (e) {}
  }

  function resetInactivityTimer() {
    if (inactivityTimerId) {
      clearTimeout(inactivityTimerId);
      inactivityTimerId = null;
    }
    if (!state.sessionToken) return;
    inactivityTimerId = setTimeout(function () {
      sendSessionEvent("inactivity");
    }, INACTIVITY_MS);
  }

  function createInlineSupportForm(detectedPlugin) {
    var form = document.createElement("form");
    form.className = "ai-chat-support-form";
    form.setAttribute("novalidate", "novalidate");

    var title = document.createElement("div");
    title.className = "ai-chat-support-form-title";
    title.textContent = "Submit a Support Request";
    form.appendChild(title);

    function makeField(labelText, el) {
      var lbl = document.createElement("label");
      lbl.textContent = labelText;
      lbl.appendChild(el);
      form.appendChild(lbl);
      return el;
    }

    var nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.required = true;
    nameInput.placeholder = "Your full name";
    makeField("Name *", nameInput);

    var emailInput = document.createElement("input");
    emailInput.type = "email";
    emailInput.required = true;
    emailInput.placeholder = "you@example.com";
    if (state.visitorEmail) emailInput.value = state.visitorEmail;
    makeField("Email Address *", emailInput);

    var pluginSelect = document.createElement("select");
    pluginSelect.required = true;
    SUPPORT_PLUGIN_OPTIONS.forEach(function (pName) {
      var opt = document.createElement("option");
      opt.value = pName;
      opt.textContent = pName;
      if (detectedPlugin && pName.toLowerCase() === detectedPlugin.toLowerCase()) {
        opt.selected = true;
      }
      pluginSelect.appendChild(opt);
    });
    makeField("Plugin *", pluginSelect);

    var subjectInput = document.createElement("input");
    subjectInput.type = "text";
    subjectInput.required = true;
    subjectInput.placeholder = "Brief summary of your issue";
    makeField("Issue Subject *", subjectInput);

    var descInput = document.createElement("textarea");
    descInput.required = true;
    descInput.placeholder = "Please describe the issue, steps tried, and any error message...";
    makeField("Detailed Description *", descInput);

    var errEl = document.createElement("div");
    errEl.className = "ai-chat-support-form-err";
    form.appendChild(errEl);

    var submitBtn = document.createElement("button");
    submitBtn.type = "submit";
    submitBtn.className = "ai-chat-support-form-submit";
    submitBtn.textContent = "Submit Support Request";
    form.appendChild(submitBtn);

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      errEl.textContent = "";
      var nm = nameInput.value.trim();
      var em = emailInput.value.trim();
      var pl = pluginSelect.value.trim();
      var sb = subjectInput.value.trim();
      var ds = descInput.value.trim();

      if (!nm || !em || !pl || !sb || !ds) {
        errEl.textContent = "Please fill in all required fields.";
        return;
      }
      if (!/^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/.test(em)) {
        errEl.textContent = "Please enter a valid email address.";
        return;
      }

      submitBtn.disabled = true;
      submitBtn.textContent = "Submitting...";
      resetInactivityTimer();

      fetch(backendUrl + "/api/support/request", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_token: state.sessionToken,
          name: nm,
          email: em,
          plugin_name: pl,
          subject: sb,
          description: ds,
        }),
      })
        .then(function (res) {
          return res.json().then(function (body) {
            if (!res.ok) throw new Error(body.detail || "Could not submit support request.");
            return body;
          });
        })
        .then(function (data) {
          var okDiv = document.createElement("div");
          okDiv.className = "ai-chat-support-form-success";
          okDiv.textContent = data.message;
          if (form.parentNode) {
            form.parentNode.replaceChild(okDiv, form);
          }
        })
        .catch(function (err) {
          submitBtn.disabled = false;
          submitBtn.textContent = "Submit Support Request";
          errEl.textContent = err.message || "Submission failed. Please try again.";
        });
    });

    return form;
  }

  function renderHistoryLoadingIndicator() {
    var loadDiv = document.createElement("div");
    loadDiv.id = "ai-chat-history-loader";
    loadDiv.className = "ai-chatbot-msg ai-chatbot-msg-bot";
    loadDiv.innerHTML =
      '<div class="ai-chatbot-bubble" style="color: #6b7280; font-style: italic; font-size: 12.5px;">Restoring previous conversation...</div>';
    messagesBox.appendChild(loadDiv);
    messagesBox.scrollTop = messagesBox.scrollHeight;
  }

  function removeHistoryLoadingIndicator() {
    var el = document.getElementById("ai-chat-history-loader");
    if (el && el.parentNode) {
      el.parentNode.removeChild(el);
    }
  }

  function fetchConfig() {
    fetch(backendUrl + "/api/widget/config/" + encodeURIComponent(publicWebsiteId))
      .then(function (res) {
        if (!res.ok) throw new Error("Config request returned status " + res.status);
        return res.json();
      })
      .then(function (data) {
        applyTheme(data);
        // If history is not being restored and no messages exist, show welcome message
        if (!isRestoringHistory && !historyLoaded && messagesBox.children.length === 0) {
          appendMessage("assistant", state.welcomeMessage, []);
        }
      })
      .catch(function (err) {
        console.warn("[AI Chatbot Widget] Config fetch warning:", err);
        if (!isRestoringHistory && !historyLoaded && messagesBox.children.length === 0) {
          appendMessage("assistant", state.welcomeMessage, []);
        }
      });
  }

  function restoreHistory(sessionId, sessionToken, onComplete) {
    if (!sessionId || !sessionToken || historyLoaded) {
      if (onComplete) onComplete();
      return;
    }

    isRestoringHistory = true;
    renderHistoryLoadingIndicator();

    var url =
      backendUrl +
      "/api/chat/history/" +
      encodeURIComponent(sessionId);

    fetch(url, {
      headers: { Authorization: "Bearer " + sessionToken },
    })
      .then(function (res) {
        if (!res.ok) throw new Error("History fetch returned status " + res.status);
        return res.json();
      })
      .then(function (data) {
        removeHistoryLoadingIndicator();
        isRestoringHistory = false;
        var messages = data.messages || [];
        if (messages.length > 0) {
          historyLoaded = true;
          // Clear any initial welcome message or loader
          messagesBox.innerHTML = "";
          messagesBox.scrollTop = 0;
          messages.forEach(function (msg) {
            appendMessage(msg.role, msg.content, msg.sources || [], {
              skipScroll: true,
              createdAt: msg.created_at || null,
              docImages: msg.doc_images || [],
              helpfulResources: msg.helpful_resources || [],
              youtubeVideos: msg.youtube_videos || [],
              supportUrl: msg.support_url || state.supportUrl,
              showSupportCta: Boolean(msg.show_support_cta),
            });
          });
          // Single, layout-settled scroll to the latest message after the full history renders.
          scrollToLatest();
        } else {
          // No history exists for this session; show welcome message if empty
          if (messagesBox.children.length === 0) {
            appendMessage("assistant", state.welcomeMessage, []);
          }
        }
        if (onComplete) onComplete();
      })
      .catch(function (err) {
        removeHistoryLoadingIndicator();
        isRestoringHistory = false;
        console.warn("[AI Chatbot Widget] History fetch notice:", err);
        // Fallback to welcome message if empty
        if (messagesBox.children.length === 0) {
          appendMessage("assistant", state.welcomeMessage, []);
        }
        if (onComplete) onComplete();
      });
  }

  function initSession(callback) {
    var cached = null;
    try {
      cached = JSON.parse(sessionStorage.getItem(storageKey) || "null");
    } catch (e) {}

    var payload = {
      public_website_id: publicWebsiteId,
      session_id: cached ? cached.session_id : null,
      visitor_id: state.visitorId,
      email: state.visitorEmail || null,
    };

    fetch(backendUrl + "/api/widget/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (res) {
        if (!res.ok) throw new Error("Session init returned status " + res.status);
        return res.json();
      })
      .then(function (data) {
        state.sessionToken = data.session_token;
        state.sessionId = data.session_id;
        try {
          sessionStorage.setItem(
            storageKey,
            JSON.stringify({
              session_token: data.session_token,
              session_id: data.session_id,
            })
          );
        } catch (e) {}

        // If resuming a cached session, automatically restore its conversation history
        if (cached && cached.session_id && !historyLoaded) {
          restoreHistory(data.session_id, data.session_token, function () {
            if (callback) callback();
          });
        } else {
          // Genuinely fresh session
          if (!historyLoaded && messagesBox.children.length === 0) {
            appendMessage("assistant", state.welcomeMessage, []);
          }
          if (callback) callback();
        }
      })
      .catch(function (err) {
        console.error("[AI Chatbot Widget] Session init failed:", err);
        appendMessage(
          "assistant",
          "Could not establish a secure chat session. Please ensure your website is authorized.",
          []
        );
      });
  }

  function sendMessage() {
    var text = inputField.value.trim();
    if (!text || state.isLoading) return;

    inputField.value = "";
    appendMessage("user", text, [], { createdAt: new Date().toISOString() });
    setTyping(true);

    function doSend() {
      if (state.quotaBlockedUntil && Date.now() < state.quotaBlockedUntil) {
        setTyping(false);
        appendMessage(
          "assistant",
          "AI quota reached. Our Groq API free-tier allowance is currently exhausted. AI responses are temporarily unavailable. Please try again after the provider's quota resets.",
          [],
          { createdAt: new Date().toISOString() }
        );
        inputField.focus();
        return;
      }
      fetch(backendUrl + "/api/chat/message", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: text,
          session_token: state.sessionToken,
        }),
      })
        .then(function (res) {
          if (res.status === 401) {
            // Token expired, re-init and retry once
            initSession(function () {
              doSend();
            });
            return null;
          }
          if (!res.ok) throw new Error("Chat response returned status " + res.status);
          return res.json();
        })
        .then(function (data) {
          if (!data) return;
          setTyping(false);
          if (data.error_code === "quota_exhausted") {
            state.quotaBlockedUntil = Date.now() + 60000;
            var quotaMsg =
              data.answer ||
              "AI quota reached. Our Groq API free-tier allowance is currently exhausted. AI responses are temporarily unavailable. Please try again after the provider's quota resets.";
            appendMessage("assistant", quotaMsg, [], {
              createdAt: data.created_at || new Date().toISOString(),
            });
            inputField.focus();
            return;
          }
          if (data.error_code === "temporary_rate_limit") {
            var tempMsg =
              data.answer ||
              "The AI assistant is temporarily busy due to high demand. Please wait a moment and try again.";
            appendMessage("assistant", tempMsg, [], {
              createdAt: data.created_at || new Date().toISOString(),
            });
            inputField.focus();
            return;
          }
          state.quotaBlockedUntil = 0;
          resetInactivityTimer();
          appendMessage("assistant", data.answer, data.sources, {
            docImages: data.doc_images || [],
            helpfulResources: data.helpful_resources || [],
            youtubeVideos: data.youtube_videos || [],
            supportUrl: data.support_url || state.supportUrl,
            showSupportCta: Boolean(data.show_support_cta),
            showSupportForm: Boolean(data.show_support_form),
            detectedPlugin: data.detected_plugin || "",
            createdAt: data.created_at || new Date().toISOString(),
          });
          inputField.focus();
        })
        .catch(function (err) {
          setTyping(false);
          console.error("[AI Chatbot Widget] Message error:", err);
          appendMessage(
            "assistant",
            "I'm sorry, but an error occurred while processing your request. Please try again.",
            []
          );
        });
    }

    if (!state.sessionToken) {
      initSession(doSend);
    } else {
      doSend();
    }
  }

  // 8. Safe DOM-ready mount & startup initialization
  function mountWidget() {
    if (
      (window.__AI_CHATBOT_WIDGET_LOADED__ && document.getElementById("ai-chatbot-widget-root")) ||
      document.getElementById("ai-chatbot-widget-root")
    ) {
      window.__AI_CHATBOT_WIDGET_MOUNT_PENDING__ = false;
      return;
    }
    if (!document.body) {
      return;
    }

    injectStylesheet();

    var menuIconSvg =
      '<svg viewBox="0 0 24 24"><path d="M12 8c1.1 0 2-.9 2-2s-.9-2-2-2-2 .9-2 2 .9 2 2 2zm0 2c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2zm0 6c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2z"/></svg>';
    var homeIconSvg =
      '<svg viewBox="0 0 24 24"><path d="M10 20v-6h4v6h5v-8h3L12 3 2 12h3v8z"/></svg>';
    var historyIconSvg =
      '<svg viewBox="0 0 24 24"><path d="M13 3a9 9 0 0 0-9 9H1l3.89 3.89.07.14L9 12H6c0-3.87 3.13-7 7-7s7 3.13 7 7-3.13 7-7 7c-1.93 0-3.68-.79-4.94-2.06l-1.42 1.42A8.954 8.954 0 0 0 13 21a9 9 0 0 0 0-18zm-1 5v5l4.28 2.54.72-1.21-3.5-2.08V8H12z"/></svg>';
    var searchIconSvg =
      '<svg viewBox="0 0 24 24"><path d="M15.5 14h-.79l-.28-.27A6.471 6.471 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z"/></svg>';
    var emailIconSvg =
      '<svg viewBox="0 0 24 24"><path d="M20 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 4-8 5-8-5V6l8 5 8-5v2z"/></svg>';

    root = document.createElement("div");
    root.id = "ai-chatbot-widget-root";
    root.className = "position-right";
    root.innerHTML = [
      '<div class="ai-chatbot-window" id="ai-chat-window">',
      '  <div class="ai-chatbot-header" id="ai-chat-header">',
      '    <div class="ai-chatbot-header-info">',
      '      <div class="ai-chatbot-title" id="ai-chat-title">AI Assistant</div>',
      '      <div class="ai-chatbot-subtitle" id="ai-chat-subtitle">Plugin &amp; Product Support</div>',
      "    </div>",
      '    <div class="ai-chatbot-header-actions">',
      '      <button class="ai-chatbot-btn-icon ai-chat-hidden" id="ai-chat-menu-btn" title="Menu" aria-label="Menu" aria-haspopup="true" aria-expanded="false">' +
        menuIconSvg +
        "</button>",
      '      <button class="ai-chatbot-btn-icon" id="ai-chat-close-btn" title="Close chat" aria-label="Close chat">' +
        closeIconSvg +
        "</button>",
      "    </div>",
      '    <div class="ai-chat-menu-dropdown" id="ai-chat-dropdown-menu" role="menu">',
      '      <button class="ai-chat-menu-item" id="ai-chat-menu-home" type="button" role="menuitem">' + homeIconSvg + "<span>Home</span></button>",
      '      <button class="ai-chat-menu-item" id="ai-chat-menu-history" type="button" role="menuitem">' + historyIconSvg + "<span>Previous Conversations</span></button>",
      '      <button class="ai-chat-menu-item" id="ai-chat-menu-search" type="button" role="menuitem">' + searchIconSvg + "<span>Search Conversations</span></button>",
      '      <button class="ai-chat-menu-item" id="ai-chat-menu-change-email" type="button" role="menuitem">' + emailIconSvg + "<span>Change Email</span></button>",
      "    </div>",
      "  </div>",
      '  <div class="ai-chat-view" id="ai-chat-view-email">',
      '    <div class="ai-chat-panel-body">',
      '      <div class="ai-chat-welcome-card">',
      '        <div class="ai-chat-welcome-title">Hi there! Welcome.</div>',
      '        <div class="ai-chat-welcome-desc">Please enter your email address to continue.</div>',
      '        <input type="email" class="ai-chat-email-input" id="ai-chat-email-input" placeholder="you@example.com" autocomplete="email" />',
      '        <div class="ai-chat-email-error" id="ai-chat-email-error">Please enter a valid email address.</div>',
      '        <button class="ai-chat-primary-btn" id="ai-chat-continue-btn" type="button">Continue</button>',
      "      </div>",
      "    </div>",
      "  </div>",
      '  <div class="ai-chat-view" id="ai-chat-view-home">',
      '    <div class="ai-chat-panel-body">',
      '      <div class="ai-chat-welcome-card">',
      '        <div class="ai-chat-welcome-title">Welcome back!</div>',
      '        <div class="ai-chat-welcome-desc" id="ai-chat-home-desc">How can we help you today?</div>',
      '        <button class="ai-chat-primary-btn" id="ai-chat-start-btn" type="button">Start a Conversation</button>',
      "      </div>",
      "    </div>",
      "  </div>",
      '  <div class="ai-chat-view" id="ai-chat-view-history">',
      '    <div class="ai-chat-panel-body">',
      '      <div id="ai-chat-history-list"></div>',
      "    </div>",
      "  </div>",
      '  <div class="ai-chat-view" id="ai-chat-view-search">',
      '    <div class="ai-chat-panel-body">',
      '      <div class="ai-chat-search-row">',
      '        <input type="text" class="ai-chat-email-input" id="ai-chat-search-input" placeholder="Search your conversations..." />',
      '        <button class="ai-chat-primary-btn" id="ai-chat-search-btn" type="button" style="width:auto;padding:10px 14px;">Search</button>',
      "      </div>",
      '      <div id="ai-chat-search-results"></div>',
      "    </div>",
      "  </div>",
      '  <div class="ai-chat-view" id="ai-chat-view-change-email">',
      '    <div class="ai-chat-panel-body">',
      '      <div class="ai-chat-welcome-card">',
      '        <div class="ai-chat-welcome-title">Change Email</div>',
      '        <div class="ai-chat-welcome-desc">Update the email address associated with your support session.</div>',
      '        <input type="email" class="ai-chat-email-input" id="ai-chat-change-email-input" placeholder="you@example.com" autocomplete="email" />',
      '        <div class="ai-chat-email-error" id="ai-chat-change-email-error">Please enter a valid email address.</div>',
      '        <button class="ai-chat-primary-btn" id="ai-chat-save-email-btn" type="button">Save Email</button>',
      "      </div>",
      "    </div>",
      "  </div>",
      '  <div class="ai-chat-view" id="ai-chat-view-chat">',
      '    <div class="ai-chatbot-messages" id="ai-chat-messages"></div>',
      '    <div class="ai-chatbot-typing" id="ai-chat-typing">',
      '      <div class="ai-chatbot-dot"></div>',
      '      <div class="ai-chatbot-dot"></div>',
      '      <div class="ai-chatbot-dot"></div>',
      "    </div>",
      '    <div class="ai-chatbot-footer">',
      '      <div class="ai-chatbot-input-row">',
      '        <input type="text" class="ai-chatbot-input" id="ai-chat-input" placeholder="Type your question..." autocomplete="off" />',
      '        <button class="ai-chatbot-send" id="ai-chat-send-btn" aria-label="Send message">' +
        sendIconSvg +
        "</button>",
      "      </div>",
      '      <div class="ai-chatbot-branding">Protected Multi-Tenant AI</div>',
      "    </div>",
      "  </div>",
      "</div>",
      '<button class="ai-chatbot-toggle" id="ai-chat-toggle-btn" aria-label="Open chat">' +
        chatIconSvg +
        "</button>",
    ].join("");

    document.body.appendChild(root);

    toggleBtn = document.getElementById("ai-chat-toggle-btn");
    chatWindow = document.getElementById("ai-chat-window");
    closeBtn = document.getElementById("ai-chat-close-btn");
    messagesBox = document.getElementById("ai-chat-messages");
    inputField = document.getElementById("ai-chat-input");
    sendBtn = document.getElementById("ai-chat-send-btn");
    typingIndicator = document.getElementById("ai-chat-typing");
    titleEl = document.getElementById("ai-chat-title");

    var menuBtn = document.getElementById("ai-chat-menu-btn");
    var dropdownMenu = document.getElementById("ai-chat-dropdown-menu");
    var menuHomeBtn = document.getElementById("ai-chat-menu-home");
    var menuHistoryBtn = document.getElementById("ai-chat-menu-history");
    var menuSearchBtn = document.getElementById("ai-chat-menu-search");
    var menuChangeEmailBtn = document.getElementById("ai-chat-menu-change-email");

    var viewEmail = document.getElementById("ai-chat-view-email");
    var viewHome = document.getElementById("ai-chat-view-home");
    var viewHistory = document.getElementById("ai-chat-view-history");
    var viewSearch = document.getElementById("ai-chat-view-search");
    var viewChangeEmail = document.getElementById("ai-chat-view-change-email");
    var viewChat = document.getElementById("ai-chat-view-chat");

    var emailInput = document.getElementById("ai-chat-email-input");
    var emailError = document.getElementById("ai-chat-email-error");
    var continueBtn = document.getElementById("ai-chat-continue-btn");
    var homeDesc = document.getElementById("ai-chat-home-desc");
    var startBtn = document.getElementById("ai-chat-start-btn");
    var historyListEl = document.getElementById("ai-chat-history-list");
    var searchInput = document.getElementById("ai-chat-search-input");
    var searchBtn = document.getElementById("ai-chat-search-btn");
    var searchResultsEl = document.getElementById("ai-chat-search-results");
    var changeEmailInput = document.getElementById("ai-chat-change-email-input");
    var changeEmailError = document.getElementById("ai-chat-change-email-error");
    var saveEmailBtn = document.getElementById("ai-chat-save-email-btn");

    function closeDropdownMenu() {
      if (dropdownMenu) dropdownMenu.classList.remove("open");
      if (menuBtn) menuBtn.setAttribute("aria-expanded", "false");
    }

    function setActiveView(viewName) {
      closeDropdownMenu();
      state.activeView = viewName;
      [
        { name: VIEWS.EMAIL_ENTRY, el: viewEmail },
        { name: VIEWS.HOME, el: viewHome },
        { name: VIEWS.HISTORY, el: viewHistory },
        { name: VIEWS.SEARCH, el: viewSearch },
        { name: VIEWS.CHANGE_EMAIL, el: viewChangeEmail },
        { name: VIEWS.CHAT, el: viewChat },
      ].forEach(function (v) {
        if (!v.el) return;
        if (v.name === viewName) v.el.classList.add("active");
        else v.el.classList.remove("active");
      });

      // Hide three-dot menu on EMAIL_ENTRY; show after email is authenticated
      if (menuBtn) {
        if (viewName === VIEWS.EMAIL_ENTRY) menuBtn.classList.add("ai-chat-hidden");
        else menuBtn.classList.remove("ai-chat-hidden");
      }

      if (viewName === VIEWS.HOME && homeDesc) {
        homeDesc.textContent = state.visitorEmail
          ? "Signed in as " + state.visitorEmail + ". Start a conversation whenever you need help."
          : "How can we help you today?";
      }
      if (viewName === VIEWS.CHANGE_EMAIL && changeEmailInput) {
        changeEmailInput.value = state.visitorEmail || "";
      }
      if (viewName === VIEWS.CHAT) {
        scrollToLatest();
      }
    }

    function authorizeVisitorSession(email, callback) {
      fetch(backendUrl + "/api/widget/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          public_website_id: publicWebsiteId,
          session_id: state.sessionId || null,
          visitor_id: state.visitorId,
          email: email,
        }),
      })
        .then(function (res) {
          if (!res.ok) throw new Error("Visitor auth returned status " + res.status);
          return res.json();
        })
        .then(function (data) {
          state.sessionToken = data.session_token;
          state.sessionId = data.session_id;
          if (data.support_url) state.supportUrl = data.support_url;
          if (callback) callback(null, data);
        })
        .catch(function (err) {
          if (callback) callback(err, null);
        });
    }

    function openConversationById(targetSessionId) {
      try {
        sessionStorage.setItem(
          storageKey,
          JSON.stringify({ session_token: state.sessionToken, session_id: targetSessionId })
        );
      } catch (e) {}
      state.sessionId = targetSessionId;
      historyLoaded = false;
      setActiveView(VIEWS.CHAT);
      initSession(function () {
        restoreHistory(targetSessionId, state.sessionToken);
      });
    }

    function loadConversationsList() {
      if (!historyListEl) return;
      if (!state.sessionToken && !isValidEmail(state.visitorEmail)) {
        setActiveView(VIEWS.EMAIL_ENTRY);
        return;
      }
      historyListEl.innerHTML = '<div class="ai-chat-welcome-desc">Loading previous conversations...</div>';
      var doFetch = function () {
        fetch(backendUrl + "/api/chat/conversations", {
          headers: { Authorization: "Bearer " + (state.sessionToken || "") },
        })
          .then(function (res) {
            if (!res.ok) throw new Error("Failed to load conversations");
            return res.json();
          })
          .then(function (data) {
            var convs = data.conversations || [];
            if (!convs.length) {
              historyListEl.innerHTML = '<div class="ai-chat-welcome-desc">No previous conversations yet.</div>';
              return;
            }
            historyListEl.innerHTML = "";
            convs.forEach(function (c) {
              var item = document.createElement("button");
              item.type = "button";
              item.className = "ai-chat-list-item";
              item.innerHTML =
                '<div class="ai-chat-list-title">' +
                escapeHtml(c.title) +
                '</div><div class="ai-chat-list-preview">' +
                escapeHtml(c.preview) +
                '</div><div class="ai-chat-list-date">' +
                escapeHtml(new Date(c.last_message_at).toLocaleString()) +
                "</div>";
              item.addEventListener("click", function () {
                openConversationById(c.session_id);
              });
              historyListEl.appendChild(item);
            });
          })
          .catch(function () {
            historyListEl.innerHTML = '<div class="ai-chat-welcome-desc">Unable to load previous conversations.</div>';
          });
      };
      if (!state.sessionToken) {
        authorizeVisitorSession(state.visitorEmail, function (err) {
          if (err) {
            historyListEl.innerHTML = '<div class="ai-chat-welcome-desc">Unable to authorize session.</div>';
            return;
          }
          doFetch();
        });
      } else {
        doFetch();
      }
    }

    function runConversationSearch() {
      if (!searchInput || !searchResultsEl) return;
      var q = searchInput.value.trim();
      if (!q) return;
      if (!state.sessionToken && !isValidEmail(state.visitorEmail)) {
        setActiveView(VIEWS.EMAIL_ENTRY);
        return;
      }
      searchResultsEl.innerHTML = '<div class="ai-chat-welcome-desc">Searching...</div>';
      var doSearch = function () {
        fetch(
          backendUrl +
            "/api/chat/conversations/search?q=" +
            encodeURIComponent(q),
          {
            headers: { Authorization: "Bearer " + (state.sessionToken || "") },
          }
        )
          .then(function (res) {
            if (!res.ok) throw new Error("Search failed");
            return res.json();
          })
          .then(function (data) {
            var results = data.results || [];
            if (!results.length) {
              searchResultsEl.innerHTML = '<div class="ai-chat-welcome-desc">No matching conversations found.</div>';
              return;
            }
            searchResultsEl.innerHTML = "";
            results.forEach(function (r) {
              var item = document.createElement("button");
              item.type = "button";
              item.className = "ai-chat-list-item";
              item.innerHTML =
                '<div class="ai-chat-list-title">' +
                escapeHtml(r.title) +
                '</div><div class="ai-chat-list-preview">' +
                escapeHtml(r.snippet) +
                '</div><div class="ai-chat-list-date">' +
                escapeHtml(new Date(r.date).toLocaleString()) +
                "</div>";
              item.addEventListener("click", function () {
                openConversationById(r.session_id);
              });
              searchResultsEl.appendChild(item);
            });
          })
          .catch(function () {
            searchResultsEl.innerHTML = '<div class="ai-chat-welcome-desc">Unable to search conversations right now.</div>';
          });
      };
      if (!state.sessionToken) {
        authorizeVisitorSession(state.visitorEmail, function (err) {
          if (err) {
            searchResultsEl.innerHTML = '<div class="ai-chat-welcome-desc">Unable to authorize session.</div>';
            return;
          }
          doSearch();
        });
      } else {
        doSearch();
      }
    }

    // Mark initialized only after DOM mount succeeds
    window.__AI_CHATBOT_WIDGET_LOADED__ = true;
    window.__AI_CHATBOT_WIDGET_MOUNT_PENDING__ = false;

    // Initial state: EMAIL_ENTRY if no valid email exists, else HOME (never auto-create a conversation)
    setActiveView(isValidEmail(state.visitorEmail) ? VIEWS.HOME : VIEWS.EMAIL_ENTRY);

    // Three-dot menu listeners
    if (menuBtn && dropdownMenu) {
      menuBtn.addEventListener("click", function (e) {
        if (e && e.stopPropagation) e.stopPropagation();
        var isNowOpen = !dropdownMenu.classList.contains("open");
        if (isNowOpen) {
          dropdownMenu.classList.add("open");
          menuBtn.setAttribute("aria-expanded", "true");
        } else {
          closeDropdownMenu();
        }
      });
    }

    if (menuHomeBtn) {
      menuHomeBtn.addEventListener("click", function () {
        setActiveView(VIEWS.HOME);
      });
    }
    if (menuHistoryBtn) {
      menuHistoryBtn.addEventListener("click", function () {
        setActiveView(VIEWS.HISTORY);
        loadConversationsList();
      });
    }
    if (menuSearchBtn) {
      menuSearchBtn.addEventListener("click", function () {
        setActiveView(VIEWS.SEARCH);
        if (searchInput) searchInput.focus();
      });
    }
    if (menuChangeEmailBtn) {
      menuChangeEmailBtn.addEventListener("click", function () {
        if (changeEmailError) changeEmailError.classList.remove("visible");
        setActiveView(VIEWS.CHANGE_EMAIL);
        if (changeEmailInput) changeEmailInput.focus();
      });
    }

    // Continue button on EMAIL_ENTRY -> validates email, authorizes visitor, goes to HOME (no conversation created)
    if (continueBtn) {
      continueBtn.addEventListener("click", function () {
        var val = emailInput ? emailInput.value.trim() : "";
        if (!isValidEmail(val)) {
          if (emailError) emailError.classList.add("visible");
          return;
        }
        if (emailError) emailError.classList.remove("visible");
        state.visitorEmail = val.toLowerCase();
        saveEmail(state.visitorEmail);
        authorizeVisitorSession(state.visitorEmail, function () {
          setActiveView(VIEWS.HOME);
        });
      });
    }

    // Save Email on CHANGE_EMAIL -> updates existing visitor email, keeps same visitorId, returns to HOME
    if (saveEmailBtn) {
      saveEmailBtn.addEventListener("click", function () {
        var val = changeEmailInput ? changeEmailInput.value.trim() : "";
        if (!isValidEmail(val)) {
          if (changeEmailError) changeEmailError.classList.add("visible");
          return;
        }
        if (changeEmailError) changeEmailError.classList.remove("visible");
        state.visitorEmail = val.toLowerCase();
        saveEmail(state.visitorEmail);
        authorizeVisitorSession(state.visitorEmail, function () {
          setActiveView(VIEWS.HOME);
        });
      });
    }

    // Start a Conversation on HOME -> ONLY place that explicitly creates a new conversation
    if (startBtn) {
      startBtn.addEventListener("click", function () {
        if (state.isStartingConversation) return;
        if (!isValidEmail(state.visitorEmail)) {
          setActiveView(VIEWS.EMAIL_ENTRY);
          return;
        }
        state.isStartingConversation = true;
        try {
          sessionStorage.removeItem(storageKey);
        } catch (e) {}
        state.sessionToken = null;
        state.sessionId = null;
        historyLoaded = false;
        isRestoringHistory = false;
        messagesBox.innerHTML = "";
        setActiveView(VIEWS.CHAT);
        initSession(function () {
          state.isStartingConversation = false;
          if (inputField) inputField.focus();
        });
      });
    }

    if (searchBtn) {
      searchBtn.addEventListener("click", runConversationSearch);
    }
    if (searchInput) {
      searchInput.addEventListener("keydown", function (e) {
        if (e.key === "Enter") {
          e.preventDefault();
          runConversationSearch();
        }
      });
    }

    toggleBtn.addEventListener("click", function () {
      state.isOpen = !state.isOpen;
      if (state.isOpen) {
        if (!isValidEmail(state.visitorEmail)) {
          setActiveView(VIEWS.EMAIL_ENTRY);
        } else if (state.activeView === VIEWS.EMAIL_ENTRY || state.activeView === VIEWS.CHANGE_EMAIL) {
          setActiveView(VIEWS.HOME);
        }
        chatWindow.classList.add("open");
        toggleBtn.innerHTML = closeIconSvg;
        sendSessionEvent("resume");
        resetInactivityTimer();
      } else {
        closeDropdownMenu();
        chatWindow.classList.remove("open");
        toggleBtn.innerHTML = chatIconSvg;
        sendSessionEvent("close");
      }
    });

    closeBtn.addEventListener("click", function () {
      state.isOpen = false;
      closeDropdownMenu();
      chatWindow.classList.remove("open");
      toggleBtn.innerHTML = chatIconSvg;
      sendSessionEvent("close");
    });

    sendBtn.addEventListener("click", sendMessage);

    inputField.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
      }
    });

    // Startup initialization: fetch branding/config only (do NOT auto-start a conversation)
    // Event delegation for click-to-zoom on all documentation images (live, history, and dynamic)
    if (messagesBox) {
      messagesBox.addEventListener("click", function (e) {
        var target = e.target;
        if (!target || target.tagName !== "IMG") return;
        var inDocImages =
          (typeof target.closest === "function" &&
            (target.closest(".ai-chat-doc-images") || target.closest(".ai-chat-doc-img-wrap"))) ||
          (target.className && target.className.indexOf("ai-chat-doc-image") !== -1);
        if (!inDocImages) return;
        var imgSrc = target.getAttribute("src") || "";
        var imgAlt = target.getAttribute("alt") || "Documentation screenshot";
        getDocImageLightbox().open(imgSrc, imgAlt);
      });
    }

    fetchConfig();
  }

  // 9. Mount immediately if document.body exists, else defer once to DOMContentLoaded
  if (document.body) {
    mountWidget();
  } else {
    window.__AI_CHATBOT_WIDGET_MOUNT_PENDING__ = true;
    document.addEventListener(
      "DOMContentLoaded",
      function onWidgetDomReady() {
        window.__AI_CHATBOT_WIDGET_MOUNT_PENDING__ = false;
        mountWidget();
      },
      { once: true }
    );
  }
})();
