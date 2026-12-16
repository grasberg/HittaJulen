// Bildsök frontend – read-only local AI image search & file listing
const state = {
  query: "",
  exclude: "",
  year: "all",
  minScore: "0.015",
  sort: "relevance",
  limit: 120,
  offset: 0,
  total: 0,
  view: "grid", // "grid" | "list"
  items: [],
  similarSource: null,
  activeLightboxIndex: -1,
  pollTimer: null,
  indexedCount: 0,
  wasIndexing: false,
};

const els = {
  rootLabel: document.getElementById("root-label"),
  btnChangeRoot: document.getElementById("btn-change-root"),
  indexPill: document.getElementById("index-pill"),
  skippedPill: document.getElementById("skipped-pill"),
  devicePill: document.getElementById("device-pill"),
  btnIndexStart: document.getElementById("btn-index-start"),
  btnIndexStop: document.getElementById("btn-index-stop"),
  progressBanner: document.getElementById("progress-banner"),
  progressPhase: document.getElementById("progress-phase"),
  progressDetail: document.getElementById("progress-detail"),
  progressBarWrap: document.getElementById("progress-bar-wrap"),
  progressFill: document.getElementById("progress-fill"),

  searchForm: document.getElementById("search-form"),
  searchInput: document.getElementById("search-input"),
  excludeInput: document.getElementById("exclude-input"),
  filterYear: document.getElementById("filter-year"),
  filterThreshold: document.getElementById("filter-threshold"),
  filterSort: document.getElementById("filter-sort"),
  filterLimit: document.getElementById("filter-limit"),

  resultsSummary: document.getElementById("results-summary"),
  resultsActions: document.getElementById("results-actions"),
  btnCopyPaths: document.getElementById("btn-copy-paths"),
  btnExportTxt: document.getElementById("btn-export-txt"),
  btnExportCsv: document.getElementById("btn-export-csv"),

  similarBanner: document.getElementById("similar-banner"),
  similarThumb: document.getElementById("similar-thumb"),
  similarName: document.getElementById("similar-name"),
  btnClearSimilar: document.getElementById("btn-clear-similar"),

  emptyState: document.getElementById("empty-state"),
  emptyTitle: document.getElementById("empty-title"),
  emptyDesc: document.getElementById("empty-desc"),
  galleryView: document.getElementById("gallery-view"),
  listView: document.getElementById("list-view"),
  fileListBody: document.getElementById("file-list-body"),
  loadMoreWrap: document.getElementById("load-more-wrap"),
  btnLoadMore: document.getElementById("btn-load-more"),

  lightbox: document.getElementById("lightbox"),
  lbTitle: document.getElementById("lightbox-title"),
  lbCounter: document.getElementById("lightbox-counter"),
  lbImg: document.getElementById("lb-img"),
  lbPrev: document.getElementById("lb-prev"),
  lbNext: document.getElementById("lb-next"),
  lbPath: document.getElementById("lb-path"),
  lbDate: document.getElementById("lb-date"),
  lbSize: document.getElementById("lb-size"),
  lbScoreRow: document.getElementById("lb-score-row"),
  lbScore: document.getElementById("lb-score"),
  lbReveal: document.getElementById("lb-reveal"),
  lbCopy: document.getElementById("lb-copy"),
  lbSimilar: document.getElementById("lb-similar"),
  lbOpen: document.getElementById("lb-open"),
  toast: document.getElementById("toast"),
};

const nf = new Intl.NumberFormat("sv-SE");
let toastTimeout = null;

function showToast(message) {
  els.toast.textContent = message;
  els.toast.hidden = false;
  clearTimeout(toastTimeout);
  toastTimeout = setTimeout(() => {
    els.toast.hidden = true;
  }, 2600);
}

function formatEta(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return "";
  const s = Math.max(0, Math.round(seconds));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return m > 0 ? `ca ${m} min ${rem} s kvar` : `ca ${rem} s kvar`;
}

function formatScoreLabel(item) {
  if (item.score == null) return "";
  // For similarity search, score is cosine similarity (~0.5-1.0); for text search, SigLIP prob
  const pct = item.score * 100;
  if (pct >= 10) return `${pct.toFixed(0)} %`;
  if (pct >= 1) return `${pct.toFixed(1)} %`;
  return `${pct.toFixed(2)} %`;
}

async function copyText(text, okMsg = "Kopierat till urklipp") {
  try {
    await navigator.clipboard.writeText(text);
    showToast(okMsg);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    showToast(okMsg);
  }
}

async function revealInExplorer(imageId) {
  try {
    const res = await fetch(`/api/reveal/${imageId}`, { method: "POST" });
    if (!res.ok) throw new Error("Kunde inte öppna Utforskaren");
    showToast("Öppnade filen i Utforskaren");
  } catch (err) {
    showToast(err.message || "Fel vid öppning i Utforskaren");
  }
}

function updateYearsDropdown(years) {
  const prev = els.filterYear.value || "all";
  els.filterYear.innerHTML = "";
  const allOpt = document.createElement("option");
  allOpt.value = "all";
  allOpt.textContent = "Alla år";
  els.filterYear.appendChild(allOpt);

  for (const y of years) {
    const opt = document.createElement("option");
    opt.value = y.year;
    opt.textContent = `${y.year} (${nf.format(y.count)})`;
    els.filterYear.appendChild(opt);
  }

  if ([...els.filterYear.options].some((o) => o.value === prev)) {
    els.filterYear.value = prev;
  }
}

async function fetchStatus() {
  try {
    const res = await fetch("/api/status");
    if (!res.ok) return;
    const data = await res.json();

    els.rootLabel.textContent = data.root;
    els.devicePill.textContent = data.device || "CPU";

    const indexed = data.indexed_count || 0;
    const skipped = data.skipped_count || 0;
    const totalDisk = data.total_on_disk || 0;
    els.indexPill.textContent =
      totalDisk > 0
        ? `${nf.format(indexed)} / ${nf.format(totalDisk)} bilder indexerade`
        : `${nf.format(indexed)} bilder indexerade`;

    if (skipped > 0) {
      els.skippedPill.hidden = false;
      els.skippedPill.textContent = `${nf.format(skipped)} textskärmdumpar exkluderade`;
    } else {
      els.skippedPill.hidden = true;
    }

    const prevIndexed = state.indexedCount;
    state.indexedCount = indexed;

    if (data.years && data.years.length > 0) {
      updateYearsDropdown(data.years);
    }

    const idx = data.indexer;
    if (idx && idx.running) {
      state.wasIndexing = true;
      els.btnIndexStart.hidden = true;
      els.btnIndexStop.hidden = false;
      els.progressBanner.hidden = false;

      if (idx.phase === "scanning") {
        els.progressPhase.textContent = "Skannar bildkatalogen…";
        els.progressDetail.textContent = "Läser filnamn i skrivskyddat läge";
        els.progressFill.style.width = "4%";
      } else if (idx.phase === "loading_model") {
        els.progressPhase.textContent = "Laddar AI-modellen (SigLIP 2) på grafikkortet…";
        els.progressDetail.textContent = `${nf.format(idx.to_process)} nya bilder att indexera`;
        els.progressFill.style.width = "8%";
      } else if (idx.phase === "indexing") {
        const done = idx.processed_this_run + (idx.skipped_this_run || 0) + idx.failed_this_run;
        const total = Math.max(idx.to_process, 1);
        const pct = Math.min(100, (done / total) * 100);
        els.progressPhase.textContent = `Indexerar bilder (${pct.toFixed(1)} %)`;
        const eta = formatEta(idx.eta_seconds);
        const skippedNote = idx.skipped_this_run ? ` • ${nf.format(idx.skipped_this_run)} textskärmdumpar hoppade över` : "";
        els.progressDetail.textContent = `${nf.format(done)} / ${nf.format(total)} kontrollerade • ${idx.images_per_sec} bilder/s${skippedNote}${eta ? ` • ${eta}` : ""}`;
        els.progressFill.style.width = `${pct.toFixed(1)}%`;
        els.progressBarWrap.setAttribute("aria-valuenow", String(Math.round(pct)));
      }
      schedulePoll(1200);
    } else {
      els.btnIndexStart.hidden = false;
      els.btnIndexStop.hidden = true;
      els.btnIndexStart.textContent =
        indexed > 0 && totalDisk > indexed ? "Fortsätt indexering" : indexed > 0 ? "Uppdatera index" : "Indexera bilder";

      if (idx && idx.phase === "error" && idx.error) {
        els.progressBanner.hidden = false;
        els.progressPhase.textContent = "Fel vid indexering";
        els.progressDetail.textContent = idx.error;
        els.progressFill.style.width = "0%";
      } else if (state.wasIndexing && idx && idx.phase === "done") {
        els.progressBanner.hidden = true;
        showToast(`Indexering klar! ${nf.format(indexed)} bilder redo för sökning.`);
        state.wasIndexing = false;
        if (state.items.length === 0) runSearch(false);
      } else {
        els.progressBanner.hidden = true;
      }

      if (prevIndexed === 0 && indexed > 0 && state.items.length === 0) {
        runSearch(false);
      }
      schedulePoll(8000);
    }
  } catch {
    schedulePoll(5000);
  }
}

function schedulePoll(ms) {
  clearTimeout(state.pollTimer);
  state.pollTimer = setTimeout(fetchStatus, ms);
}

function buildSearchParams(offset = 0, limitOverride = null) {
  const params = new URLSearchParams();
  if (state.query) params.set("q", state.query);
  if (state.exclude) params.set("exclude", state.exclude);
  if (state.year && state.year !== "all") params.set("year", state.year);
  params.set("min_score", state.minScore);
  params.set("sort", state.sort);
  params.set("limit", String(limitOverride ?? state.limit));
  params.set("offset", String(offset));
  return params;
}

async function runSearch(append = false) {
  state.similarSource = null;
  els.similarBanner.hidden = true;

  if (!append) {
    state.offset = 0;
    els.resultsSummary.textContent = state.query
      ? `Söker efter "${state.query}"…`
      : "Hämtar bilder…";
  }

  const params = buildSearchParams(state.offset);
  try {
    const res = await fetch(`/api/search?${params.toString()}`);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || "Sökningen misslyckades");
    }
    const data = await res.json();
    state.total = data.total;
    if (append) {
      state.items = state.items.concat(data.items);
    } else {
      state.items = data.items;
    }
    renderResults(data.elapsed_ms);
  } catch (err) {
    els.resultsSummary.textContent = err.message || "Fel vid sökning";
  }
}

async function runSimilarSearch(imageId) {
  els.resultsSummary.textContent = "Letar upp liknande bilder…";
  const params = new URLSearchParams({
    year: state.year,
    limit: String(Math.min(state.limit, 250)),
  });
  try {
    const res = await fetch(`/api/similar/${imageId}?${params.toString()}`);
    if (!res.ok) throw new Error("Kunde inte hitta liknande bilder");
    const data = await res.json();
    state.similarSource = data.source;
    state.items = data.items;
    state.total = data.total;
    state.offset = 0;

    els.similarThumb.src = data.source.thumb_url;
    els.similarName.textContent = `${data.source.filename} (${data.source.rel_dir || data.source.year})`;
    els.similarBanner.hidden = false;

    renderResults(data.elapsed_ms);
  } catch (err) {
    showToast(err.message || "Fel vid likhetssökning");
  }
}

function renderResults(elapsedMs) {
  const count = state.items.length;
  const total = state.total;

  // Summary bar
  if (state.indexedCount === 0 && total === 0) {
    els.resultsSummary.textContent = "Inga bilder indexerade ännu.";
    els.resultsActions.hidden = true;
    els.emptyState.hidden = false;
    els.emptyTitle.textContent = "Inga bilder indexerade ännu";
    els.emptyDesc.innerHTML =
      'Klicka på <strong>Indexera bilder</strong> uppe till höger för att börja analysera dina bilder lokalt. Originalfilerna rörs aldrig.';
    els.galleryView.innerHTML = "";
    els.fileListBody.innerHTML = "";
    els.loadMoreWrap.hidden = true;
    return;
  }

  if (count === 0) {
    els.resultsSummary.innerHTML = state.query
      ? `Inga bilder matchade <strong>"${escapeHtml(state.query)}"</strong> med vald träffsäkerhet.`
      : "Inga bilder hittades för valt år.";
    els.resultsActions.hidden = true;
    els.emptyState.hidden = false;
    els.emptyTitle.textContent = "Inga träffar";
    els.emptyDesc.textContent =
      "Prova att sänka Träffsäkerhet till 'Bred' eller använd ett annat sökord (svenska eller engelska).";
    els.galleryView.innerHTML = "";
    els.fileListBody.innerHTML = "";
    els.loadMoreWrap.hidden = true;
    return;
  }

  els.emptyState.hidden = true;
  els.resultsActions.hidden = false;
  els.btnExportTxt.hidden = !state.query || Boolean(state.similarSource);
  els.btnExportCsv.hidden = !state.query || Boolean(state.similarSource);

  const timeNote = elapsedMs != null ? ` på ${elapsedMs} ms` : "";
  if (state.similarSource) {
    els.resultsSummary.innerHTML = `Visar <strong>${nf.format(count)}</strong> liknande filer${timeNote}`;
  } else if (state.query) {
    els.resultsSummary.innerHTML = `Hittade <strong>${nf.format(total)}</strong> matchande filer för <strong>"${escapeHtml(state.query)}"</strong> (visar ${nf.format(count)})${timeNote}`;
  } else {
    els.resultsSummary.innerHTML = `Visar <strong>${nf.format(count)}</strong> av ${nf.format(total)} indexerade bilder`;
  }

  // Toggle grid vs list
  const isList = state.view === "list";
  els.galleryView.hidden = isList;
  els.listView.hidden = !isList;

  if (isList) {
    renderFileList();
  } else {
    renderGallery();
  }

  els.loadMoreWrap.hidden = Boolean(state.similarSource) || count >= total;
}

function renderGallery() {
  const frag = document.createDocumentFragment();
  state.items.forEach((item, index) => {
    const card = document.createElement("article");
    // Only apply content-visibility: auto strictly below the initial fold
    card.className = index >= 12 ? "photo-card card-deferred" : "photo-card";

    const thumbBtn = document.createElement("button");
    thumbBtn.type = "button";
    thumbBtn.className = "photo-thumb-btn";
    thumbBtn.setAttribute("aria-label", `Förhandsgranska ${item.filename}`);
    thumbBtn.addEventListener("click", () => openLightbox(index));

    const img = document.createElement("img");
    img.src = item.thumb_url;
    img.alt = item.filename;
    img.loading = index < 8 ? "eager" : "lazy";
    img.decoding = "async";
    thumbBtn.appendChild(img);

    if (item.score != null) {
      const badge = document.createElement("span");
      badge.className = "score-badge";
      badge.textContent = formatScoreLabel(item);
      thumbBtn.appendChild(badge);
    }

    const meta = document.createElement("div");
    meta.className = "photo-meta";

    const name = document.createElement("div");
    name.className = "photo-name";
    name.title = item.path;
    name.textContent = item.filename;

    const sub = document.createElement("div");
    sub.className = "photo-sub";
    sub.title = item.path;
    sub.textContent = [item.date_taken || item.year, item.rel_dir].filter(Boolean).join(" • ");

    const actions = document.createElement("div");
    actions.className = "photo-actions";

    const btnReveal = document.createElement("button");
    btnReveal.type = "button";
    btnReveal.className = "mini-btn";
    btnReveal.textContent = "Visa i mapp";
    btnReveal.addEventListener("click", () => revealInExplorer(item.id));

    const btnCopy = document.createElement("button");
    btnCopy.type = "button";
    btnCopy.className = "mini-btn";
    btnCopy.textContent = "Kopiera sökväg";
    btnCopy.addEventListener("click", () => copyText(item.path, "Filsökväg kopierad"));

    actions.append(btnReveal, btnCopy);
    meta.append(name, sub, actions);
    card.append(thumbBtn, meta);
    frag.appendChild(card);
  });

  els.galleryView.innerHTML = "";
  els.galleryView.appendChild(frag);
}

function renderFileList() {
  const frag = document.createDocumentFragment();
  state.items.forEach((item, index) => {
    const tr = document.createElement("tr");
    if (index >= 16) tr.className = "row-deferred";

    const tdThumb = document.createElement("td");
    tdThumb.className = "col-thumb";
    const tBtn = document.createElement("button");
    tBtn.type = "button";
    tBtn.className = "list-thumb-btn";
    tBtn.setAttribute("aria-label", `Förhandsgranska ${item.filename}`);
    tBtn.addEventListener("click", () => openLightbox(index));
    const img = document.createElement("img");
    img.src = item.thumb_url;
    img.alt = item.filename;
    img.loading = index < 12 ? "eager" : "lazy";
    img.decoding = "async";
    tBtn.appendChild(img);
    tdThumb.appendChild(tBtn);

    const tdFile = document.createElement("td");
    const fName = document.createElement("div");
    fName.className = "file-primary";
    fName.textContent = item.filename;
    const fPath = document.createElement("div");
    fPath.className = "file-path";
    fPath.textContent = item.path;
    tdFile.append(fName, fPath);

    const tdYear = document.createElement("td");
    tdYear.className = "col-year";
    tdYear.textContent = item.date_taken || item.year;

    const tdScore = document.createElement("td");
    tdScore.className = "col-score";
    tdScore.textContent = item.score != null ? formatScoreLabel(item) : "–";

    const tdActions = document.createElement("td");
    tdActions.className = "col-actions";
    const rowAct = document.createElement("div");
    rowAct.className = "row-actions";

    const bReveal = document.createElement("button");
    bReveal.type = "button";
    bReveal.className = "btn btn-secondary btn-sm";
    bReveal.textContent = "Visa i mapp";
    bReveal.addEventListener("click", () => revealInExplorer(item.id));

    const bCopy = document.createElement("button");
    bCopy.type = "button";
    bCopy.className = "btn btn-ghost btn-sm";
    bCopy.textContent = "Kopiera";
    bCopy.addEventListener("click", () => copyText(item.path, "Filsökväg kopierad"));

    const bSim = document.createElement("button");
    bSim.type = "button";
    bSim.className = "btn btn-ghost btn-sm";
    bSim.textContent = "Liknande";
    bSim.addEventListener("click", () => runSimilarSearch(item.id));

    rowAct.append(bReveal, bCopy, bSim);
    tdActions.appendChild(rowAct);

    tr.append(tdThumb, tdFile, tdYear, tdScore, tdActions);
    frag.appendChild(tr);
  });

  els.fileListBody.innerHTML = "";
  els.fileListBody.appendChild(frag);
}

/* Lightbox (<dialog>) */
function openLightbox(index) {
  if (index < 0 || index >= state.items.length) return;
  state.activeLightboxIndex = index;
  updateLightboxContent();
  if (!els.lightbox.open) {
    els.lightbox.showModal();
  }
}

function updateLightboxContent() {
  const item = state.items[state.activeLightboxIndex];
  if (!item) return;

  els.lbTitle.textContent = item.filename;
  els.lbCounter.textContent = `${state.activeLightboxIndex + 1} / ${state.items.length}`;
  els.lbImg.src = item.image_url;
  els.lbImg.alt = item.filename;
  els.lbPath.textContent = item.path;
  els.lbDate.textContent = item.date_taken ? `${item.date_taken} (${item.year})` : item.year;
  const dims = item.width && item.height ? `${item.width} × ${item.height} px • ` : "";
  els.lbSize.textContent = `${dims}${item.size_label}`;

  if (item.score != null) {
    els.lbScoreRow.hidden = false;
    els.lbScore.textContent = formatScoreLabel(item);
  } else {
    els.lbScoreRow.hidden = true;
  }

  els.lbOpen.href = item.image_url;
  els.lbPrev.disabled = state.activeLightboxIndex <= 0;
  els.lbNext.disabled = state.activeLightboxIndex >= state.items.length - 1;
}

// Fallback for browsers without native <dialog closedby="any">
if (!("closedBy" in HTMLDialogElement.prototype)) {
  const outside = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  let pressedOutside = false;
  els.lightbox.addEventListener("pointerdown", (e) => {
    pressedOutside = outside(e, els.lightbox);
  });
  els.lightbox.addEventListener("pointerup", (e) => {
    if (pressedOutside && outside(e, els.lightbox)) els.lightbox.close();
  });
}

els.lightbox.addEventListener("close", () => {
  els.lightbox.returnValue = "";
  els.lbImg.removeAttribute("src");
});

els.lbPrev.addEventListener("click", () => {
  if (state.activeLightboxIndex > 0) {
    state.activeLightboxIndex -= 1;
    updateLightboxContent();
  }
});

els.lbNext.addEventListener("click", () => {
  if (state.activeLightboxIndex < state.items.length - 1) {
    state.activeLightboxIndex += 1;
    updateLightboxContent();
  }
});

document.addEventListener("keydown", (e) => {
  if (!els.lightbox.open) return;
  if (e.key === "ArrowLeft") {
    e.preventDefault();
    els.lbPrev.click();
  } else if (e.key === "ArrowRight") {
    e.preventDefault();
    els.lbNext.click();
  }
});

els.lbReveal.addEventListener("click", () => {
  const item = state.items[state.activeLightboxIndex];
  if (item) revealInExplorer(item.id);
});

els.lbCopy.addEventListener("click", () => {
  const item = state.items[state.activeLightboxIndex];
  if (item) copyText(item.path, "Filsökväg kopierad");
});

els.lbSimilar.addEventListener("click", () => {
  const item = state.items[state.activeLightboxIndex];
  if (item) {
    els.lightbox.close();
    runSimilarSearch(item.id);
  }
});

/* Event bindings */
els.searchForm.addEventListener("submit", (e) => {
  e.preventDefault();
  state.query = els.searchInput.value.trim();
  state.exclude = els.excludeInput.value.trim();
  syncActiveChips();
  runSearch(false);
});

document.querySelectorAll(".chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    const q = chip.dataset.query || "";
    els.searchInput.value = q;
    state.query = q;
    syncActiveChips();
    runSearch(false);
  });
});

function syncActiveChips() {
  const qLower = state.query.toLowerCase();
  document.querySelectorAll(".chip").forEach((chip) => {
    chip.classList.toggle("is-active", (chip.dataset.query || "").toLowerCase() === qLower && qLower !== "");
  });
}

els.filterYear.addEventListener("change", () => {
  state.year = els.filterYear.value;
  if (state.similarSource) {
    runSimilarSearch(state.similarSource.id);
  } else {
    runSearch(false);
  }
});

els.filterThreshold.addEventListener("change", () => {
  state.minScore = els.filterThreshold.value;
  runSearch(false);
});

els.filterSort.addEventListener("change", () => {
  state.sort = els.filterSort.value;
  runSearch(false);
});

els.filterLimit.addEventListener("change", () => {
  state.limit = Number(els.filterLimit.value) || 120;
  runSearch(false);
});

document.querySelectorAll(".view-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const nextView = btn.dataset.view;
    if (nextView === state.view) return;
    state.view = nextView;
    document.querySelectorAll(".view-btn").forEach((b) => {
      const active = b.dataset.view === state.view;
      b.classList.toggle("is-active", active);
      b.setAttribute("aria-pressed", String(active));
    });
    renderResults();
  });
});

els.btnLoadMore.addEventListener("click", () => {
  state.offset = state.items.length;
  runSearch(true);
});

els.btnClearSimilar.addEventListener("click", () => {
  runSearch(false);
});

els.btnCopyPaths.addEventListener("click", () => {
  const paths = state.items.map((i) => i.path).join("\r\n");
  copyText(paths, `Kopierade ${nf.format(state.items.length)} filsökvägar`);
});

els.btnExportTxt.addEventListener("click", () => {
  const params = buildSearchParams(0, Math.min(Math.max(state.total, state.limit), 5000));
  params.set("fmt", "txt");
  window.location.href = `/api/export?${params.toString()}`;
});

els.btnExportCsv.addEventListener("click", () => {
  const params = buildSearchParams(0, Math.min(Math.max(state.total, state.limit), 5000));
  params.set("fmt", "csv");
  window.location.href = `/api/export?${params.toString()}`;
});

els.btnIndexStart.addEventListener("click", async () => {
  els.btnIndexStart.disabled = true;
  try {
    await fetch("/api/index/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ skip_text_screenshots: true }),
    });
    showToast("Indexering startad i bakgrunden");
    fetchStatus();
  } finally {
    els.btnIndexStart.disabled = false;
  }
});

els.btnIndexStop.addEventListener("click", async () => {
  await fetch("/api/index/stop", { method: "POST" });
  showToast("Pausar indexering efter pågående batch…");
  fetchStatus();
});

els.btnChangeRoot.addEventListener("click", async () => {
  els.btnChangeRoot.disabled = true;
  try {
    const res = await fetch("/api/pick-folder", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      if (!data.cancelled && data.root) {
        els.rootLabel.textContent = data.root;
        showToast(`Bildmapp ändrad till ${data.root}`);
        fetchStatus();
      }
      return;
    }
    // Fallback prompt if native OS folder picker is unavailable
    const manual = window.prompt("Ange fullständig sökväg till din bildmapp:", els.rootLabel.textContent || "");
    if (manual && manual.trim()) {
      const setRes = await fetch("/api/root", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ root: manual.trim() }),
      });
      if (!setRes.ok) {
        const err = await setRes.json().catch(() => ({}));
        throw new Error(err.detail || "Ogiltig mapp");
      }
      showToast("Bildmapp uppdaterad");
      fetchStatus();
    }
  } catch (err) {
    showToast(err.message || "Kunde inte byta bildmapp");
  } finally {
    els.btnChangeRoot.disabled = false;
  }
});

function escapeHtml(str) {
  return str
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

// Initial boot
fetchStatus().then(() => runSearch(false));
