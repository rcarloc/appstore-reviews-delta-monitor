"use strict";

const PAIN_PATTERNS = [
  ["crash_bug", /\b(crash\w*|freez\w*|froze|bug\w*|glitch\w*|broken|won'?t open|unresponsive)\b/i],
  ["pricing_billing", /\b(pric\w*|expensive|overpriced|subscription\w*|charg\w*|refund\w*|paywall\w*|cancel\w*|scam|money)\b/i],
  ["login_auth", /\b(log ?in|sign ?in|password\w*|verif\w*|locked out|2fa|otp|auth\w*)\b/i],
  ["slow_performance", /\b(slow\w*|lag\w*|loading|battery|drain\w*|memory|sluggish)\b/i],
  ["sync_data_loss", /\b(sync\w*|lost|disappear\w*|delet\w*|missing data|backup|corrupt\w*)\b/i],
  ["support_ux", /\b(support|customer service|confus\w*|unusable|update ruined|useless|terrible ui)\b/i],
];

function parseTarget(raw) {
  const val = String(raw || "").trim();
  if (!val) return { appId: null, countryHint: null, searchTerm: null };

  const pure = val.match(/^(?:id)?(\d{4,})$/i);
  if (pure) return { appId: pure[1], countryHint: null, searchTerm: null };

  if (val.includes("://") || val.includes("apps.apple.com") || val.includes("itunes.apple.com")) {
    const ccMatch = val.match(/\/([a-z]{2})\/app\//i);
    const idMatch = val.match(/\bid(\d{4,})\b/i);
    if (idMatch) {
      return {
        appId: idMatch[1],
        countryHint: ccMatch ? ccMatch[1].toLowerCase() : null,
        searchTerm: null,
      };
    }
  }

  return { appId: null, countryHint: null, searchTerm: val };
}

function detectPainTags(title, content) {
  const blob = `${title || ""} ${content || ""}`;
  return PAIN_PATTERNS.filter(([, re]) => re.test(blob))
    .map(([name]) => name)
    .sort();
}

function csvEscape(v) {
  const s = String(v == null ? "" : v);
  if (/[",\n\r]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

function toCsv(rows) {
  const cols = [
    "reviewId",
    "appName",
    "country",
    "rating",
    "appVersion",
    "painTags",
    "title",
    "content",
    "author",
    "updatedAt",
    "reviewUrl",
  ];
  const header = cols.join(",");
  const lines = rows.map((r) =>
    cols
      .map((c) => {
        const val = c === "painTags" ? (r[c] || []).join(";") : r[c];
        return csvEscape(val);
      })
      .join(",")
  );
  return [header, ...lines].join("\r\n");
}

function labelOf(node) {
  if (node && typeof node === "object" && "label" in node) return String(node.label || "");
  return node == null ? "" : String(node);
}

if (typeof document !== "undefined") {
  let allReviews = [];
  let starMode = "all";
  let activeTag = "";

  const $ = (id) => document.getElementById(id);

  function downloadFile(name, mime, text) {
    const blob = new Blob([text], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function filteredReviews() {
    const q = ($("filter-q").value || "").trim().toLowerCase();
    return allReviews.filter((r) => {
      if (starMode === "low" && r.rating > 2) return false;
      if (starMode === "mid" && r.rating !== 3) return false;
      if (starMode === "high" && r.rating < 4) return false;
      if (activeTag && !(r.painTags || []).includes(activeTag)) return false;
      if (q) {
        const hay = `${r.title} ${r.content} ${r.author} ${r.appVersion}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderTagChips() {
    const counts = {};
    for (const r of allReviews) {
      for (const t of r.painTags || []) counts[t] = (counts[t] || 0) + 1;
    }
    const wrap = $("tag-chips");
    wrap.innerHTML = "";
    const allBtn = document.createElement("button");
    allBtn.type = "button";
    allBtn.className = "chip" + (activeTag === "" ? " active" : "");
    allBtn.textContent = `All Tags (${allReviews.length})`;
    allBtn.onclick = () => {
      activeTag = "";
      renderTagChips();
      renderReviews();
    };
    wrap.appendChild(allBtn);

    Object.entries(counts)
      .sort((a, b) => b[1] - a[1])
      .forEach(([tag, cnt]) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip" + (activeTag === tag ? " active" : "");
        b.textContent = `${tag} (${cnt})`;
        b.onclick = () => {
          activeTag = activeTag === tag ? "" : tag;
          renderTagChips();
          renderReviews();
        };
        wrap.appendChild(b);
      });
  }

  function renderReviews() {
    const rows = filteredReviews();
    $("result-count").textContent = `Showing ${rows.length} of ${allReviews.length} fetched reviews`;
    const list = $("reviews-list");
    list.innerHTML = "";
    if (!rows.length) {
      list.innerHTML = '<div class="empty">No reviews match the active filters.</div>';
      return;
    }
    const frag = document.createDocumentFragment();
    for (const r of rows) {
      const card = document.createElement("article");
      card.className = "card";
      const stars = "\u2605".repeat(r.rating) + "\u2606".repeat(5 - r.rating);
      const tagsHtml = (r.painTags || [])
        .map((t) => `<span class="tag">${t}</span>`)
        .join(" ");
      card.innerHTML = `
        <div class="card-head">
          <span class="stars r${r.rating}">${stars} (${r.rating}/5)</span>
          <span class="meta">v${r.appVersion || "?"} &middot; ${r.country.toUpperCase()} &middot; ${(r.updatedAt || "").slice(0, 10)}</span>
        </div>
        <h3></h3>
        <p class="body"></p>
        <div class="card-foot">
          <span class="author"></span>
          <span class="tags">${tagsHtml}</span>
        </div>
      `;
      card.querySelector("h3").textContent = r.title || "(No title)";
      card.querySelector(".body").textContent = r.content || "";
      card.querySelector(".author").textContent = r.author ? `by ${r.author}` : "";
      frag.appendChild(card);
    }
    list.appendChild(frag);
  }

  async function resolveApp(rawTarget, defaultCountry) {
    const parsed = parseTarget(rawTarget);
    const cc = parsed.countryHint || defaultCountry || "us";
    let url;
    if (parsed.appId) {
      url = `https://itunes.apple.com/lookup?id=${encodeURIComponent(parsed.appId)}&country=${encodeURIComponent(cc)}`;
    } else if (parsed.searchTerm) {
      url = `https://itunes.apple.com/search?term=${encodeURIComponent(parsed.searchTerm)}&entity=software&country=${encodeURIComponent(cc)}&limit=1`;
    } else {
      throw new Error("Enter an App Store URL, numeric ID, or app name.");
    }
    const res = await fetch(url);
    if (!res.ok) throw new Error(`iTunes lookup HTTP ${res.status}`);
    const data = await res.json();
    const hit = (data.results || [])[0];
    if (!hit) throw new Error("App not found on Apple App Store.");
    return { meta: hit, country: cc };
  }

  async function runFetch() {
    const status = $("status");
    const target = $("app-input").value.trim();
    const countryInput = ($("country-input").value || "us").trim().toLowerCase() || "us";
    status.textContent = "Resolving app & fetching latest App Store RSS pages...";
    $("fetch-btn").disabled = true;
    try {
      const { meta, country } = await resolveApp(target, countryInput);
      const appId = String(meta.trackId);
      const appName = meta.trackName || "";
      const collected = [];
      const seen = new Set();

      for (let page = 1; page <= 2; page++) {
        const rssUrl = `https://itunes.apple.com/${country}/rss/customerreviews/page=${page}/id=${appId}/sortBy=mostRecent/json`;
        const r = await fetch(rssUrl);
        if (!r.ok) break;
        const json = await r.json();
        const rawEntry = json && json.feed ? json.feed.entry : null;
        const entries = !rawEntry ? [] : Array.isArray(rawEntry) ? rawEntry : [rawEntry];
        if (!entries.length) break;
        for (const e of entries) {
          if (!e || !("im:rating" in e)) continue;
          const rid = labelOf(e.id);
          if (!rid || seen.has(rid)) continue;
          seen.add(rid);
          const title = labelOf(e.title);
          const content = labelOf(e.content);
          collected.push({
            reviewId: rid,
            appId,
            appName,
            country,
            rating: parseInt(labelOf(e["im:rating"]), 10) || 0,
            appVersion: labelOf(e["im:version"]),
            title,
            content,
            painTags: detectPainTags(title, content),
            author: labelOf(e.author && e.author.name),
            updatedAt: labelOf(e.updated),
            reviewUrl: meta.trackViewUrl || `https://apps.apple.com/${country}/app/id${appId}`,
          });
        }
      }

      allReviews = collected;
      activeTag = "";
      $("app-banner").style.display = "flex";
      $("app-title").textContent = `${appName} (ID: ${appId})`;
      $("app-meta").textContent = `${meta.sellerName || ""} · Avg ${(meta.averageUserRating || 0).toFixed(2)}★ (${(meta.userRatingCount || 0).toLocaleString()} ratings) · v${meta.version || "?"}`;
      status.textContent = `Loaded ${collected.length} most recent ${country.toUpperCase()} reviews cleanly from Apple iTunes API.`;
      renderTagChips();
      renderReviews();
    } catch (err) {
      status.textContent = `Error: ${err.message}`;
    } finally {
      $("fetch-btn").disabled = false;
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    $("fetch-btn").addEventListener("click", runFetch);
    $("filter-q").addEventListener("input", renderReviews);
    document.querySelectorAll("[data-star]").forEach((btn) => {
      btn.addEventListener("click", () => {
        starMode = btn.getAttribute("data-star");
        document.querySelectorAll("[data-star]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        renderReviews();
      });
    });
    document.querySelectorAll("[data-example]").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("app-input").value = btn.getAttribute("data-example");
        runFetch();
      });
    });
    $("dl-csv").addEventListener("click", () => {
      const rows = filteredReviews();
      if (rows.length) downloadFile("appstore-reviews.csv", "text/csv;charset=utf-8", toCsv(rows));
    });
    $("dl-json").addEventListener("click", () => {
      const rows = filteredReviews();
      if (rows.length) downloadFile("appstore-reviews.json", "application/json;charset=utf-8", JSON.stringify(rows, null, 2));
    });
    runFetch();
  });
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { parseTarget, detectPainTags, toCsv };
}
