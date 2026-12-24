// Inline source citation pills with hover preview cards for assistant responses.

const GITHUB_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><path d="M12 2C6.48 2 2 6.58 2 12.26c0 4.54 2.87 8.39 6.84 9.75.5.09.68-.22.68-.49 0-.24-.01-1.04-.01-1.89-2.78.62-3.37-1.21-3.37-1.21-.45-1.19-1.11-1.5-1.11-1.5-.91-.64.07-.63.07-.63 1 .07 1.53 1.06 1.53 1.06.89 1.57 2.34 1.12 2.91.85.09-.66.35-1.12.63-1.38-2.22-.26-4.56-1.14-4.56-5.07 0-1.12.39-2.03 1.03-2.75-.1-.26-.45-1.3.1-2.71 0 0 .84-.28 2.75 1.05A9.3 9.3 0 0 1 12 6.84c.85 0 1.71.12 2.51.35 1.91-1.33 2.75-1.05 2.75-1.05.55 1.41.2 2.45.1 2.71.64.72 1.03 1.63 1.03 2.75 0 3.94-2.34 4.81-4.57 5.06.36.32.68.94.68 1.9 0 1.37-.01 2.48-.01 2.82 0 .27.18.59.69.49A10.27 10.27 0 0 0 22 12.26C22 6.58 17.52 2 12 2Z"/></svg>';
const GLOBE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3.6 9h16.8M3.6 15h16.8M12 3a13 13 0 0 0 0 18M12 3a13 13 0 0 1 0 18"/></svg>';
const DOC_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3.5h8l4 4V20a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 5 20V5A1.5 1.5 0 0 1 6.5 3.5Z"/><path d="M14 3.5V8h4M8.5 12.5h7M8.5 16h5"/></svg>';

const KNOWN_SITES = [
  { match: /(^|\.)github\.com$/i, name: "GitHub", icon: GITHUB_ICON },
  { match: /(^|\.)arxiv\.org$/i, name: "arXiv", icon: DOC_ICON },
  { match: /(^|\.)thecvf\.com$/i, name: "CVF", icon: DOC_ICON },
  { match: /(^|\.)doi\.org$/i, name: "DOI", icon: DOC_ICON },
  { match: /(^|\.)cnki\.net$/i, name: "知网", icon: DOC_ICON },
  { match: /(^|\.)huggingface\.co$/i, name: "Hugging Face", icon: GLOBE_ICON },
  { match: /(^|\.)ieee\.org$/i, name: "IEEE", icon: DOC_ICON },
  { match: /(^|\.)springer\.com$/i, name: "Springer", icon: DOC_ICON },
  { match: /(^|\.)sciencedirect\.com$/i, name: "ScienceDirect", icon: DOC_ICON },
  { match: /(^|\.)openreview\.net$/i, name: "OpenReview", icon: DOC_ICON },
  { match: /(^|\.)neurips\.cc$/i, name: "NeurIPS", icon: DOC_ICON },
  { match: /(^|\.)aclanthology\.org$/i, name: "ACL", icon: DOC_ICON },
  { match: /(^|\.)paperswithcode\.com$/i, name: "PapersWithCode", icon: DOC_ICON },
  { match: /(^|\.)pytorch\.org$/i, name: "PyTorch", icon: GLOBE_ICON },
  { match: /(^|\.)zhihu\.com$/i, name: "知乎", icon: GLOBE_ICON },
  { match: /(^|\.)wikipedia\.org$/i, name: "Wikipedia", icon: GLOBE_ICON },
];

let popoverEl = null;
let hideTimer = null;

function ensurePopover() {
  if (popoverEl) return popoverEl;
  const card = document.createElement("a");
  card.className = "citation-popover";
  card.target = "_blank";
  card.rel = "noopener noreferrer";
  card.hidden = true;
  card.addEventListener("pointerenter", () => window.clearTimeout(hideTimer));
  card.addEventListener("pointerleave", () => scheduleHide());
  document.body.append(card);
  popoverEl = card;
  return card;
}

function scheduleHide() {
  window.clearTimeout(hideTimer);
  hideTimer = window.setTimeout(() => {
    if (popoverEl) popoverEl.hidden = true;
  }, 140);
}

function showPopover(anchor, meta) {
  window.clearTimeout(hideTimer);
  const card = ensurePopover();
  card.href = meta.url;
  card.replaceChildren();

  const siteRow = document.createElement("div");
  siteRow.className = "citation-popover-site";
  const icon = document.createElement("span");
  icon.className = "citation-pill-icon";
  icon.innerHTML = meta.icon;
  const siteName = document.createElement("span");
  siteName.textContent = meta.siteName;
  siteRow.append(icon, siteName);

  const title = document.createElement("p");
  title.className = "citation-popover-title";
  title.textContent = meta.title;

  card.append(siteRow, title);

  if (meta.snippet) {
    const snippet = document.createElement("p");
    snippet.className = "citation-popover-snippet";
    snippet.textContent = meta.snippet;
    card.append(snippet);
  }

  const urlText = document.createElement("p");
  urlText.className = "citation-popover-url";
  urlText.textContent = meta.url;
  card.append(urlText);

  card.hidden = false;

  const rect = anchor.getBoundingClientRect();
  const cardRect = card.getBoundingClientRect();
  const gap = 8;
  const margin = 12;

  let top = rect.bottom + gap;
  if (top + cardRect.height > window.innerHeight - margin && rect.top - gap - cardRect.height >= margin) {
    top = rect.top - gap - cardRect.height;
  }
  top = Math.max(margin, Math.min(top, window.innerHeight - cardRect.height - margin));

  let left = rect.left;
  if (left + cardRect.width > window.innerWidth - margin) {
    left = window.innerWidth - cardRect.width - margin;
  }
  left = Math.max(margin, left);

  card.style.top = `${Math.round(top)}px`;
  card.style.left = `${Math.round(left)}px`;
}

function resolveSiteInfo(urlObj) {
  const host = urlObj.hostname.toLowerCase();
  for (const entry of KNOWN_SITES) {
    if (entry.match.test(host)) {
      return { siteName: entry.name, icon: entry.icon };
    }
  }
  const cleanHost = host.replace(/^www\./, "");
  const parts = cleanHost.split(".");
  let shortName = cleanHost;
  if (parts.length >= 2) {
    const candidate = parts[parts.length - 2];
    if (candidate.length >= 2 && !["edu", "com", "org", "gov", "ac", "co", "net"].includes(candidate)) {
      shortName = candidate;
    } else if (parts.length >= 3) {
      shortName = parts[parts.length - 3];
    }
  }
  return { siteName: shortName, icon: GLOBE_ICON };
}

function fallbackTitleFromUrl(urlObj, siteName) {
  const segments = urlObj.pathname
    .split("/")
    .filter(Boolean)
    .map((part) => {
      try { return decodeURIComponent(part); }
      catch { return part; }
    });
  if (urlObj.hostname.toLowerCase().endsWith("github.com") && segments.length >= 2) {
    return `${siteName} - ${segments[0]}/${segments[1]}`;
  }
  const last = segments[segments.length - 1];
  if (last) {
    const cleaned = last.replace(/\.(html?|pdf|php)$/i, "").replace(/[_-]+/g, " ").trim();
    if (cleaned.length >= 4) return cleaned;
  }
  return `${siteName} · ${urlObj.hostname.replace(/^www\./, "")}`;
}

function extractContextTitle(anchor) {
  const prev = anchor.previousSibling;
  if (prev && prev.nodeType === Node.TEXT_NODE) {
    const raw = prev.textContent || "";
    const trimmed = raw.replace(/[\s：:、，,（(]+$/, "").trim();
    if (trimmed) {
      const sentence = trimmed.split(/[。！？!?\n]/).pop()?.trim() || "";
      if (sentence.length >= 3 && sentence.length <= 80) return sentence;
    }
  }
  return "";
}

function isTrailingCitationLink(anchor) {
  const next = anchor.nextSibling;
  const nextText = next && next.nodeType === Node.TEXT_NODE ? (next.textContent || "").trim() : "";
  const atEnd = !next || nextText === "" || /^[。！？!?；;，,、）)\]]+$/.test(nextText);
  const prev = anchor.previousSibling;
  const prevText = prev && prev.nodeType === Node.TEXT_NODE ? (prev.textContent || "").trimEnd() : "";
  const afterSentenceEnd = !prevText || /[。！？!?；;：:）)\]]$/.test(prevText);
  return atEnd && afterSentenceEnd;
}

function trimTrailingColon(node) {
  if (!node || node.nodeType !== Node.TEXT_NODE) return;
  const text = node.textContent || "";
  if (/[:：]\s*$/.test(text)) {
    node.textContent = text.replace(/\s*[:：]\s*$/, "");
  }
}

function unwrapEmptyParens(anchor) {
  const prev = anchor.previousSibling;
  const next = anchor.nextSibling;
  if (!prev || !next || prev.nodeType !== Node.TEXT_NODE || next.nodeType !== Node.TEXT_NODE) return;
  const p = prev.textContent || "";
  const n = next.textContent || "";
  if ((/[（(]\s*$/.test(p) && /^\s*[）)]/.test(n))) {
    prev.textContent = p.replace(/\s*[（(]\s*$/, "");
    next.textContent = n.replace(/^\s*[）)]/, "");
  }
}

function buildCitationPill(meta) {
  const pill = document.createElement("a");
  pill.className = "citation-pill";
  pill.href = meta.url;
  pill.target = "_blank";
  pill.rel = "noopener noreferrer";
  pill.setAttribute("aria-label", `来源：${meta.siteName} - ${meta.title}`);

  const icon = document.createElement("span");
  icon.className = "citation-pill-icon";
  icon.innerHTML = meta.icon;

  const label = document.createElement("span");
  label.textContent = meta.siteName;

  pill.append(icon, label);
  pill.addEventListener("pointerenter", () => showPopover(pill, meta));
  pill.addEventListener("pointerleave", () => scheduleHide());
  pill.addEventListener("focus", () => showPopover(pill, meta));
  pill.addEventListener("blur", () => scheduleHide());
  return pill;
}

export function enhanceAssistantCitations(container) {
  if (!container) return;
  const anchors = Array.from(container.querySelectorAll("a[href]"));

  for (const anchor of anchors) {
    if (anchor.classList.contains("citation-pill")) continue;
    const rawHref = anchor.getAttribute("href") || "";
    let urlObj;
    try {
      urlObj = new URL(rawHref, window.location.origin);
    } catch {
      continue;
    }
    if (urlObj.protocol !== "http:" && urlObj.protocol !== "https:") continue;

    const url = urlObj.href;
    const { siteName, icon } = resolveSiteInfo(urlObj);
    const rawText = (anchor.textContent || "").trim();
    const rawTitleAttr = (anchor.getAttribute("title") || "").trim();
    const isBareUrl = !rawText || /^https?:\/\//i.test(rawText) || rawText === url;
    const trailingCitation = isTrailingCitationLink(anchor);

    const contextTitle = isBareUrl ? extractContextTitle(anchor) : "";
    const resolvedTitle = !isBareUrl
      ? rawText
      : (rawTitleAttr || contextTitle || fallbackTitleFromUrl(urlObj, siteName));
    const resolvedSnippet = !isBareUrl ? rawTitleAttr : (contextTitle && rawTitleAttr && rawTitleAttr !== contextTitle ? rawTitleAttr : "");

    const meta = {
      url,
      siteName,
      icon,
      title: resolvedTitle,
      snippet: resolvedSnippet,
    };

    const pill = buildCitationPill(meta);

    if (isBareUrl) {
      unwrapEmptyParens(anchor);
      trimTrailingColon(anchor.previousSibling);
      anchor.replaceWith(pill);
    } else if (trailingCitation) {
      unwrapEmptyParens(anchor);
      anchor.replaceWith(pill);
    } else {
      // Mid-sentence link: preserve readable text inline and append compact source pill right after it.
      const textNode = document.createTextNode(rawText);
      anchor.replaceWith(textNode, pill);
    }
  }
}

window.addEventListener("scroll", () => {
  if (popoverEl && !popoverEl.hidden) popoverEl.hidden = true;
}, true);
