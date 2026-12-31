const grid = document.querySelector("#story-grid");
const emptyState = document.querySelector("#empty-state");
const searchInput = document.querySelector("#search");
const uploadModal = document.querySelector("#upload-modal");
const storyModal = document.querySelector("#story-modal");
const dashboardModal = document.querySelector("#dashboard-modal");
const loginModal = document.querySelector("#login-modal");
const toast = document.querySelector("#toast");
const GENRES = ["Fantasía", "Ciencia ficción", "Misterio", "Romance"];
const DEFAULT_PALETTE = ["#172136", "#53657a", "#d8c5b0"];

let stories = [];
let currentUser = null;
let csrfToken = null;
let selectedCategory = "Todas";
let selectedKeyword = "";
let currentView = "explorar";
let query = "";
let toastTimer;
let detailStoryId = null;
let authMode = "login";
let pendingPanel = null;
let coverData = null;
const STATIC_DEMO = location.hostname.endsWith(".github.io");
let adsenseClient = "";
let adsenseSlot = "";

class ApiError extends Error {
  constructor(message, status, details = {}) {
    super(message);
    this.status = status;
    this.details = details;
  }
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  const body = options.body;
  if (body !== undefined) headers.set("Content-Type", "application/json");
  if (csrfToken && !["/api/auth/register", "/api/auth/login"].includes(path)) {
    headers.set("X-CSRF-Token", csrfToken);
  }
  const response = await fetch(path, {
    ...options,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
    headers,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(payload.error || "No se pudo completar la solicitud.", response.status, payload);
  if (payload.csrfToken) csrfToken = payload.csrfToken;
  return payload;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

function createArtwork(palette = DEFAULT_PALETTE, seed = 0) {
  const [sky, horizon, glow] = palette;
  const stars = Array.from({ length: 36 }, (_, index) => {
    const x = (index * 97 + seed * 71 + 31) % 800;
    const y = (index * 53 + seed * 29 + 17) % 385;
    return `<circle cx="${x}" cy="${y}" r="${index % 7 === 0 ? 2 : 1}" fill="#fff8dc" opacity="${(0.24 + (index % 5) * 0.14).toFixed(2)}"/>`;
  }).join("");
  const shift = seed * 31;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600" preserveAspectRatio="xMidYMid slice"><defs><linearGradient id="sky" x2="0" y2="1"><stop stop-color="${sky}"/><stop offset="1" stop-color="${horizon}"/></linearGradient><radialGradient id="glow"><stop stop-color="${glow}" stop-opacity=".95"/><stop offset="1" stop-color="${glow}" stop-opacity="0"/></radialGradient><linearGradient id="land" x2=".2" y2="1"><stop stop-color="${horizon}"/><stop offset="1" stop-color="${sky}"/></linearGradient></defs><rect width="800" height="600" fill="url(#sky)"/><circle cx="${555 - shift % 160}" cy="${205 + shift % 45}" r="184" fill="url(#glow)" opacity=".78"/>${stars}<circle cx="${555 - shift % 160}" cy="${205 + shift % 45}" r="75" fill="${glow}" opacity=".82"/><circle cx="${555 - shift % 160}" cy="${205 + shift % 45}" r="87" fill="none" stroke="${glow}" stroke-opacity=".55"/><path d="M0 405Q130 325 256 403T505 375T800 350V600H0Z" fill="${horizon}" opacity=".85"/><path d="M0 462Q137 392 280 449T540 430T800 400V600H0Z" fill="url(#land)"/><path d="M0 518Q170 456 322 511T610 478T800 489V600H0Z" fill="${sky}" opacity=".72"/>${Array.from({ length: 9 }, (_, i) => { const x = 40 + i * 96 + (seed * 13) % 40; const y = 438 + (i % 3) * 30; const height = 30 + (i % 4) * 12; return `<path d="M${x} ${y + height}l10 -${height} 10 ${height}m-10 -${height / 2}l-9 ${height / 3}m9 -${height / 3}l9 ${height / 4}" fill="none" stroke="${glow}" stroke-opacity=".27" stroke-width="2"/>`; }).join("")}</svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
}

function formatViews(value) {
  const count = Number(value) || 0;
  return count >= 1000 ? `${(count / 1000).toFixed(1)}k` : String(count);
}

function formatDate(value, options = { day: "numeric", month: "long" }) {
  if (!value) return "—";
  return new Intl.DateTimeFormat("es", { ...options, timeZone: "UTC" }).format(new Date(`${value}T00:00:00Z`));
}

function normalizeStory(story, index) {
  return {
    ...story,
    creator: story.creator || "Creador",
    category: story.category || story.genre || "Fantasía",
    keywords: Array.isArray(story.keywords) ? story.keywords : [],
    palette: DEFAULT_PALETTE,
    viewsLabel: formatViews(story.views),
    seed: index,
  };
}

async function loadStories() {
  if (STATIC_DEMO) {
    stories = [];
    renderStories();
    renderKeywords();
    return;
  }
  try {
    const result = await api("/api/stories");
    stories = result.stories.map(normalizeStory);
    renderStories();
    renderKeywords();
  } catch (error) {
    showToast(error.message);
  }
}

async function loadSession() {
  if (STATIC_DEMO) {
    currentUser = null;
    csrfToken = null;
    updateIdentity();
    document.querySelector("#static-demo-note").hidden = false;
    return;
  }
  try {
    const result = await api("/api/session");
    currentUser = result.user;
    csrfToken = result.csrfToken;
    adsenseClient = result.adsenseClient || "";
    adsenseSlot = result.adsenseSlot || "";
    initAdSense();
    updateIdentity();
  } catch (error) {
    showToast(error.message);
  }
}

function updateIdentity() {
  const button = document.querySelector("#login-button");
  if (currentUser) {
    button.textContent = (currentUser.username || currentUser.email).slice(0, 1).toLocaleUpperCase("es");
    button.setAttribute("aria-label", `Cuenta de ${currentUser.username}`);
  } else {
    button.textContent = "M";
    button.setAttribute("aria-label", "Iniciar sesión");
  }

  function initAdSense() {
    if (!adsenseClient || !adsenseSlot) return;
    if (!document.querySelector('script[data-fabula-adsense]')) {
      const script = document.createElement("script");
      script.async = true;
      script.crossOrigin = "anonymous";
      script.dataset.fabulaAdsense = "true";
      script.src = `https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=${encodeURIComponent(adsenseClient)}`;
      document.head.append(script);
    }
    document.querySelectorAll(".fabula-ad-slot").forEach((slot) => {
      slot.dataset.adClient = adsenseClient;
      slot.dataset.adSlot = adsenseSlot;
      slot.classList.remove("hidden");
    });
    try {
      (window.adsbygoogle = window.adsbygoogle || []).push({});
    } catch (error) {
      showToast("El bloque publicitario aún no está disponible.");
    }
  }
}

function showToast(message) {
  toast.textContent = message;
  toast.classList.add("visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast.classList.remove("visible"), 3200);
}

function openModal(dialog) {
  if (!dialog.open) dialog.showModal();
}

function getFilteredStories() {
  const normalizedQuery = query.trim().toLocaleLowerCase("es");
  let visible = stories.filter((story) => {
    const matchesCategory = selectedCategory === "Todas" || story.category === selectedCategory;
    const matchesKeyword = !selectedKeyword || story.keywords.some((keyword) => keyword.toLocaleLowerCase("es") === selectedKeyword);
    const haystack = `${story.title} ${story.creator} ${story.category} ${story.keywords.join(" ")}`.toLocaleLowerCase("es");
    return matchesCategory && matchesKeyword && (!normalizedQuery || haystack.includes(normalizedQuery));
  });
  if (currentView === "tendencias") visible = [...visible].sort((a, b) => Number(b.views) - Number(a.views));
  if (currentView === "siguiendo") visible = [];
  return visible;
}

function renderStories() {
  const visible = getFilteredStories();
  grid.innerHTML = visible.map((story) => {
    const cover = story.coverUrl || createArtwork(story.palette, story.seed);
    const keywords = story.keywords.slice(0, 3).map((tag) => `<span class="story-keyword">#${escapeHtml(tag)}</span>`).join("");
    return `
      <article class="story-card" data-story-id="${escapeHtml(story.id)}">
        <div class="story-cover" style="background-image:linear-gradient(0deg,rgba(10,11,9,.1),rgba(10,11,9,.1)),url('${escapeHtml(cover)}')">
          <div class="cover-top">
            <span class="cover-tag">${escapeHtml(story.category)}</span>
            <button class="like-button${story.liked ? " liked" : ""}" data-like="${escapeHtml(story.id)}" aria-label="${story.liked ? "Quitar me gusta" : "Me gusta"}" aria-pressed="${Boolean(story.liked)}">${story.liked ? "♥" : "♡"}</button>
          </div>
          <div class="cover-overlay"><button class="play-button" data-open-story="${escapeHtml(story.id)}" aria-label="Ver ${escapeHtml(story.title)}">▶</button></div>
          <div class="cover-bottom">
            <span class="cover-creator"><span class="creator-avatar">${escapeHtml(story.creator.slice(0, 2).toLocaleUpperCase("es"))}</span>${escapeHtml(story.creator)}</span>
            <span class="cover-views">▶ ${escapeHtml(story.viewsLabel)}</span>
          </div>
        </div>
        <div class="story-info">
          <div class="story-title-row">
            <button class="story-title" data-open-story="${escapeHtml(story.id)}">${escapeHtml(story.title)}</button>
          </div>
          <div class="story-meta"><span>${escapeHtml(story.category)}</span><span class="meta-dot">·</span><span>${escapeHtml(story.viewsLabel)} vistas</span></div>
          <div class="story-keywords">${keywords}</div>
        </div>
      </article>`;
  }).join("");
  const hasStories = visible.length > 0;
  emptyState.classList.toggle("hidden", hasStories);
  grid.classList.toggle("hidden", !hasStories);
  if (!hasStories) {
    const hasPublishedStories = stories.length > 0;
    document.querySelector("#empty-title").textContent = hasPublishedStories
      ? "No encontramos historias"
      : "Aún no hay historias publicadas";
    document.querySelector("#empty-copy").textContent = hasPublishedStories
      ? "Prueba otra búsqueda o explora todas las categorías."
      : "Las historias aparecerán aquí cuando el propietario apruebe las primeras creaciones.";
    document.querySelector("#clear-filters").classList.toggle("hidden", !hasPublishedStories);
  }
  document.querySelector("#load-more").classList.toggle("hidden", !hasStories);
}

function renderKeywords() {
  const keywords = [...new Set(stories.flatMap((story) => story.keywords))].slice(0, 12);
  document.querySelector("#keyword-tags").innerHTML = `
    <span class="keyword-label">PALABRAS CLAVE</span>
    ${keywords.map((word) => `<button class="keyword-chip${selectedKeyword === word.toLocaleLowerCase("es") ? " active" : ""}" data-keyword="${escapeHtml(word.toLocaleLowerCase("es"))}">#${escapeHtml(word)}</button>`).join("")}
  `;
}

function updateFilters() {
  query = searchInput.value;
  renderStories();
  renderKeywords();
}

function showAuth(mode = "login", afterLogin = null) {
  authMode = mode;
  pendingPanel = afterLogin;
  const isRegister = mode === "register";
  document.querySelector("#username").hidden = !isRegister;
  document.querySelector('label[for="username"]').hidden = !isRegister;
  document.querySelector("#username").required = isRegister;
  document.querySelector("#password").autocomplete = isRegister ? "new-password" : "current-password";
  document.querySelector("#auth-submit").innerHTML = isRegister
    ? 'Crear cuenta <span aria-hidden="true">→</span>'
    : 'Iniciar sesión <span aria-hidden="true">→</span>';
  document.querySelector("#auth-toggle").textContent = isRegister
    ? "¿Ya tienes cuenta? Inicia sesión"
    : "¿No tienes cuenta? Regístrate";
  document.querySelector("#auth-note").textContent = isRegister
    ? "La contraseña debe tener al menos 12 caracteres."
    : "Usa una contraseña única; nunca la compartas.";
  openModal(loginModal);
}

function requestLogin(action) {
  if (STATIC_DEMO) {
    showToast("Esta vista pública es estática. Registro, pagos y cargas estarán disponibles con un servidor.");
    return false;
  }
  if (!currentUser) {
    showAuth("login", action);
    return false;
  }
  return true;
}

async function openStory(id) {
  const story = stories.find((item) => item.id === id);
  if (!story) return;
  detailStoryId = id;
  const player = document.querySelector("#detail-player");
  player.replaceChildren();
  player.style.backgroundImage = story.coverUrl
    ? `url("${story.coverUrl}")`
    : `url("${createArtwork(story.palette, story.seed)}")`;
  if (story.videoUrl) {
    const video = document.createElement("video");
    video.src = story.videoUrl;
    video.controls = true;
    video.autoplay = true;
    video.playsInline = true;
    video.addEventListener("error", () => showToast("No se pudo reproducir el video."));
    player.append(video);
  } else {
    const message = document.createElement("span");
    message.className = "detail-player-placeholder";
    message.textContent = "Vista previa de la historia";
    player.append(message);
  }
  document.querySelector("#detail-category").textContent = story.category;
  document.querySelector("#story-modal-title").textContent = story.title;
  document.querySelector("#detail-description").textContent = story.description;
  document.querySelector("#detail-creator").innerHTML =
    `<span class="creator-avatar">${escapeHtml(story.creator.slice(0, 2).toLocaleUpperCase("es"))}</span> Creada por <strong>${escapeHtml(story.creator)}</strong>`;
  document.querySelector("#detail-views").textContent = `▶ ${story.viewsLabel} visualizaciones`;
  document.querySelector("#detail-like").textContent = story.liked ? "♥ Te gusta" : "♡ Me gusta";
  const unlock = document.querySelector("#detail-unlock");
  unlock.disabled = Boolean(story.adFree);
  unlock.textContent = story.adFree ? "Desbloqueada sin anuncios" : "Desbloquear · 5 ✦";
  openModal(storyModal);
  recordStoryView(story.id);
}

async function recordStoryView(id) {
  try {
    const result = await api(`/api/stories/${encodeURIComponent(id)}/view`, { method: "POST", body: {} });
    if (result.coinsEarned) {
      showToast(`¡Recompensa diaria! +${result.coinsEarned} monedas.`);
      if (document.querySelector("#user-panel").classList.contains("active-panel")) await loadUserPanel();
    } else if (currentUser && result.coinBalance > 0) {
      showToast("Ya recogiste la recompensa de hoy. ¡Sigue disfrutando historias!");
    }
    const story = stories.find((item) => item.id === id);
    if (story) {
      story.views = Number(story.views || 0) + 1;
      story.viewsLabel = formatViews(story.views);
      renderStories();
    }
  } catch (error) {
    showToast(error.message);
  }
}

async function toggleLike(id) {
  if (!requestLogin("user")) return;
  try {
    const result = await api(`/api/stories/${encodeURIComponent(id)}/like`, { method: "POST", body: {} });
    const story = stories.find((item) => item.id === id);
    if (story) {
      story.liked = result.liked;
      story.likes = result.likes;
    }
    renderStories();
    showToast(result.liked ? "Historia añadida a tus favoritas." : "Se quitó de tus favoritas.");
  } catch (error) {
    showToast(error.message);
  }
}

async function unlockStory(id) {
  if (!requestLogin("user")) return;
  try {
    const result = await api(`/api/stories/${encodeURIComponent(id)}/ad-free`, { method: "POST", body: {} });
    const story = stories.find((item) => item.id === id);
    if (story) story.adFree = true;
    document.querySelector("#detail-unlock").disabled = true;
    document.querySelector("#detail-unlock").textContent = "Desbloqueada sin anuncios";
    showToast(result.charged ? `Historia desbloqueada. Saldo: ${result.coinBalance} monedas.` : "Esta historia ya estaba desbloqueada.");
    if (document.querySelector("#user-panel").classList.contains("active-panel")) await loadUserPanel();
  } catch (error) {
    showToast(error.message);
  }
}

async function openDashboard(panel = "user") {
  if (!requestLogin(panel)) return;
  openModal(dashboardModal);
  selectDashboardTab(panel);
}

function selectDashboardTab(panel) {
  document.querySelectorAll(".dashboard-tab").forEach((tab) => {
    const active = tab.dataset.panel === panel;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".dashboard-panel").forEach((section) => {
    const active = section.id === `${panel}-panel`;
    section.classList.toggle("hidden", !active);
    section.classList.toggle("active-panel", active);
  });
  if (panel === "user") loadUserPanel();
  if (panel === "creator") loadCreatorPanel();
  if (panel === "owner") loadOwnerQueue();
}

async function loadUserPanel() {
  try {
    const data = await api("/api/dashboard/user");
    document.querySelector("#coin-balance").textContent = data.coins;
    document.querySelector("#user-calendar").innerHTML = data.week.map((day) => {
      const weekday = new Intl.DateTimeFormat("es", { weekday: "short", timeZone: "UTC" })
        .format(new Date(`${day.date}T00:00:00Z`)).replace(".", "");
      return `<div class="calendar-day${day.today ? " today" : ""}${day.earned ? " earned" : ""}${!day.earned && day.date > new Date().toISOString().slice(0, 10) ? " future" : ""}">
        <span>${escapeHtml(weekday)}</span><strong>${day.day}</strong><small>${day.earned ? `+${day.coins} ✦` : day.today ? "Hoy" : "·"}</small>
      </div>`;
    }).join("");
    const today = data.week.find((day) => day.today);
    document.querySelector("#calendar-status").textContent = today?.earned
      ? "¡Recompensa de hoy recogida! Vuelve mañana para sumar más monedas."
      : "Abre una historia aprobada para recoger las monedas de hoy.";
    document.querySelector("#coin-history").innerHTML = data.transactions.length
      ? data.transactions.map((transaction) => `<div class="coin-history-row">
          <span>${escapeHtml(transaction.reason)}</span><strong class="${transaction.amount < 0 ? "spent" : "earned"}">${transaction.amount > 0 ? "+" : ""}${transaction.amount} ✦</strong>
        </div>`).join("")
      : '<p class="dashboard-empty">Tus recompensas y desbloqueos aparecerán aquí.</p>';
    document.querySelector("#dashboard-modal .unlock-cost").textContent = `${data.adFreeCost} monedas por historia`;
  } catch (error) {
    showToast(error.message);
  }
}

async function loadCreatorPanel() {
  try {
    const data = await api("/api/dashboard/creator");
    currentUser.creatorEligible = data.creatorEligible;
    document.querySelector("#owner-tab").classList.toggle("hidden", !data.owner);
    const hasCreatorAccess = data.creatorEligible || data.owner;
    document.querySelector("#creator-onboarding").classList.toggle("hidden", hasCreatorAccess);
    document.querySelector("#creator-workspace").classList.toggle("hidden", !hasCreatorAccess);
    if (!hasCreatorAccess) return;
    const metrics = [
      ["Visualizaciones", data.stats.views],
      ["Me gusta", data.stats.likes],
      ["Historias", data.stats.storyCount],
      ["En revisión", data.stats.pending],
      ["Ingresos", `$${Number(data.stats.estimatedEarnings).toFixed(2)}`],
    ];
    document.querySelector("#creator-metrics").innerHTML = metrics.map(([label, value]) => {
      const formatted = typeof value === "number" ? value.toLocaleString("es") : value;
      return `<div class="metric-card"><small>${escapeHtml(label)}</small><strong>${escapeHtml(formatted)}</strong></div>`;
    }).join("");
    document.querySelector("#payout-date").textContent = `Próximo día de pago: ${formatDate(data.payoutDate)} · ${data.sharePercent}% de participación`;
    if (data.payoutAccount) {
      document.querySelector("#paypal-email").value = data.payoutAccount.recipient_email || "";
    }
    document.querySelector("#creator-stories").innerHTML = data.stories.length
      ? data.stories.map((story) => `<article class="creator-story-row">
          <div><strong>${escapeHtml(story.title)}</strong><span>${escapeHtml(story.genre)} · ${Number(story.views).toLocaleString("es")} vistas · ${Number(story.likes).toLocaleString("es")} me gusta</span>
          ${story.review_reason ? `<small class="review-reason">${escapeHtml(story.review_reason)}</small>` : ""}</div>
          <span class="status-pill status-${escapeHtml(story.status)}">${statusLabel(story.status)}</span>
        </article>`).join("")
      : '<p class="dashboard-empty">Aún no has enviado historias.</p>';
    document.querySelector("#warning-list").innerHTML = data.warnings.length
      ? data.warnings.map((warning) => `<p class="warning-item"><strong>${escapeHtml(formatDate(warning.created_at.slice(0, 10)))}</strong>${escapeHtml(warning.reason)}</p>`).join("")
      : '<p class="dashboard-empty">Sin amonestaciones. ¡Gracias por seguir las reglas!</p>';
    const suspensionNotice = document.querySelector("#suspension-notice");
    suspensionNotice.classList.toggle("hidden", !data.suspension);
    suspensionNotice.textContent = data.suspension
      ? `Suspensión activa hasta ${formatDate(data.suspension.suspended_until.slice(0, 10))}: ${data.suspension.reason}`
      : "";
    document.querySelector("#creator-payouts").innerHTML = data.payouts.length
      ? `<h4 class="dashboard-subtitle">Pagos programados</h4>${data.payouts.map((payout) => `
          <div class="payout-history-row"><span>${escapeHtml(payout.period)} · ${escapeHtml(formatDate(payout.date))}</span><strong>$${Number(payout.amount).toFixed(2)} USD</strong><small>${escapeHtml(payout.status)}</small></div>
        `).join("")}`
      : '<p class="dashboard-footnote">El historial de pagos aparecerá cuando cierre el primer período mensual.</p>';
  } catch (error) {
    showToast(error.message);
  }
}

function statusLabel(status) {
  return ({ pending: "En revisión", approved: "Aprobada", rejected: "Rechazada" })[status] || status;
}

async function loadOwnerQueue() {
  try {
    const result = await api("/api/admin/pending");
    const queue = document.querySelector("#review-queue");
    queue.innerHTML = result.stories.length
      ? result.stories.map((story) => `<article class="review-card" data-review-id="${escapeHtml(story.id)}">
          <div class="review-cover" style="background-image:url('${escapeHtml(story.coverUrl)}')"></div>
          <div class="review-content"><span class="eyebrow">${escapeHtml(story.category)} · ${escapeHtml(story.creatorEmail)}</span>
            <h4>${escapeHtml(story.title)}</h4><p>${escapeHtml(story.description)}</p>
            <video class="review-video" controls preload="metadata" src="${escapeHtml(story.videoUrl)}"></video>
            <div class="story-keywords">${story.keywords.map((word) => `<span class="story-keyword">#${escapeHtml(word)}</span>`).join("")}</div>
            <label class="field-label" for="reject-${escapeHtml(story.id)}">Motivo si la rechazas</label>
            <input class="text-field rejection-reason" id="reject-${escapeHtml(story.id)}" minlength="8" maxlength="300" placeholder="Explica qué regla incumple" />
            <div class="review-actions"><button class="button button-primary" data-review-action="approve" data-story-id="${escapeHtml(story.id)}">Aprobar</button>
            <button class="button button-secondary" data-review-action="reject" data-story-id="${escapeHtml(story.id)}">Rechazar y amonestar</button></div>
          </div>
        </article>`).join("")
      : '<div class="dashboard-empty">No hay historias pendientes de revisión.</div>';
  } catch (error) {
    showToast(error.message);
  }
}

async function reviewStory(id, action, button) {
  const card = button.closest("[data-review-id]");
  const reason = card.querySelector(".rejection-reason").value.trim();
  if (action === "reject" && reason.length < 8) {
    card.querySelector(".rejection-reason").focus();
    showToast("Escribe un motivo de rechazo de al menos 8 caracteres.");
    return;
  }
  try {
    await api(`/api/admin/stories/${encodeURIComponent(id)}/review`, {
      method: "POST",
      body: { action, reason },
    });
    showToast(action === "approve" ? "Historia aprobada y publicada." : "Historia rechazada; se registró una amonestación.");
    await loadOwnerQueue();
    await loadCreatorPanel();
    await loadStories();
  } catch (error) {
    showToast(error.message);
  }
}

function fileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("load", () => resolve(reader.result));
    reader.addEventListener("error", () => reject(new Error(`No se pudo leer ${file.name}.`)));
    reader.readAsDataURL(file);
  });
}

function uploadStory() {
  if (!requestLogin("creator")) return;
  if (currentUser.role !== "owner" && currentUser.creatorEligible !== true) {
    openDashboard("creator");
    showToast("Antes de publicar, revisa y acepta los criterios del programa de creadores.");
    return;
  }
  openModal(uploadModal);
}

document.querySelector("#categories").addEventListener("click", (event) => {
  const button = event.target.closest("[data-category]");
  if (!button) return;
  selectedCategory = button.dataset.category;
  document.querySelectorAll(".category-chip").forEach((chip) => chip.classList.toggle("selected", chip === button));
  updateFilters();
});

document.querySelector("#keyword-tags").addEventListener("click", (event) => {
  const button = event.target.closest("[data-keyword]");
  if (!button) return;
  selectedKeyword = selectedKeyword === button.dataset.keyword ? "" : button.dataset.keyword;
  updateFilters();
});

document.querySelectorAll(".nav-link").forEach((button) => {
  if (button.dataset.openPanel) {
    button.addEventListener("click", () => {
      document.querySelectorAll(".nav-link").forEach((link) => link.classList.toggle("active", link === button));
      openDashboard(button.dataset.openPanel);
    });
    return;
  }
  button.addEventListener("click", () => {
    currentView = button.dataset.view;
    document.querySelectorAll(".nav-link").forEach((link) => link.classList.toggle("active", link === button));
    if (currentView === "siguiendo") showToast("Inicia sesión para ver a los creadores que sigues.");
    updateFilters();
  });
});

searchInput.addEventListener("input", updateFilters);
document.addEventListener("keydown", (event) => {
  if (event.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) {
    event.preventDefault();
    searchInput.focus();
  }
  if (event.key === "Escape") document.querySelectorAll("dialog[open]").forEach((dialog) => dialog.close());
});

grid.addEventListener("click", (event) => {
  const likeButton = event.target.closest("[data-like]");
  if (likeButton) {
    toggleLike(likeButton.dataset.like);
    return;
  }
  const openButton = event.target.closest("[data-open-story]");
  if (openButton) openStory(openButton.dataset.openStory);
});

document.querySelector("#detail-like").addEventListener("click", () => {
  if (detailStoryId) toggleLike(detailStoryId);
});
document.querySelector("#detail-unlock").addEventListener("click", () => {
  if (detailStoryId) unlockStory(detailStoryId);
});

document.querySelectorAll("#hero-upload, #banner-upload, #creator-upload").forEach((button) => {
  button.addEventListener("click", uploadStory);
});
document.querySelector("#user-panel-button").addEventListener("click", () => openDashboard("user"));
document.querySelector("#creator-panel-button").addEventListener("click", () => openDashboard("creator"));
document.querySelector("#login-button").addEventListener("click", () => {
  if (currentUser) openDashboard("user");
  else showAuth("login");
});
document.querySelector("#logout-button").addEventListener("click", async () => {
  try {
    await api("/api/auth/logout", { method: "POST", body: {} });
    currentUser = null;
    csrfToken = null;
    updateIdentity();
    dashboardModal.close();
    await loadStories();
    showToast("Sesión cerrada.");
  } catch (error) {
    showToast(error.message);
  }
});

document.querySelectorAll(".dashboard-tab").forEach((button) => {
  button.addEventListener("click", () => selectDashboardTab(button.dataset.panel));
});
document.querySelector("#payout-account-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const paypalEmail = document.querySelector("#paypal-email").value.trim();
  try {
    await api("/api/payout/account", { method: "POST", body: { paypalEmail } });
    showToast("Dirección de cobro PayPal guardada. Requiere verificación externa.");
  } catch (error) {
    showToast(error.message);
  }
});
document.querySelector("#run-payouts").addEventListener("click", async () => {
  if (!window.confirm("Ejecutar pagos reales pendientes con PayPal? Esta acción transfiere dinero.")) return;
  try {
    const result = await api("/api/admin/payouts/run", {
      method: "POST",
      body: { confirm: true },
    });
    showToast(result.executed
      ? `Lote creado: ${result.executed} pagos procesándose.`
      : "No hay pagos pendientes.");
  } catch (error) {
    showToast(error.message);
  }
});
document.querySelector("#apply-creator").addEventListener("click", async () => {
  if (!document.querySelector("#accept-creator-rules").checked) {
    showToast("Acepta las reglas y criterios para continuar.");
    return;
  }
  try {
    const result = await api("/api/creator/apply", { method: "POST", body: { acceptedRules: true } });
    currentUser = { ...currentUser, role: result.role, creatorEligible: true };
    document.querySelector("#accept-creator-rules").checked = false;
    showToast(result.message);
    await loadCreatorPanel();
  } catch (error) {
    showToast(error.message);
  }
});

document.querySelector("#view-all").addEventListener("click", () => {
  selectedCategory = "Todas";
  selectedKeyword = "";
  currentView = "explorar";
  query = "";
  searchInput.value = "";
  document.querySelectorAll(".category-chip").forEach((chip) => chip.classList.toggle("selected", chip.dataset.category === "Todas"));
  document.querySelectorAll(".nav-link").forEach((link) => link.classList.toggle("active", link.dataset.view === "explorar"));
  updateFilters();
});
document.querySelector("#clear-filters").addEventListener("click", () => document.querySelector("#view-all").click());
document.querySelector("#load-more").addEventListener("click", () => showToast("¡Pronto habrá más historias!"));

document.querySelectorAll("[data-close]").forEach((button) => {
  button.addEventListener("click", () => button.closest("dialog").close());
});
document.querySelectorAll("dialog").forEach((dialog) => {
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
});

document.querySelector("#auth-toggle").addEventListener("click", () => {
  showAuth(authMode === "login" ? "register" : "login", pendingPanel);
});

document.querySelector("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = {
    email: document.querySelector("#email").value.trim(),
    password: document.querySelector("#password").value,
  };
  if (authMode === "register") body.username = document.querySelector("#username").value.trim();
  const path = authMode === "register" ? "/api/auth/register" : "/api/auth/login";
  try {
    const result = await api(path, { method: "POST", body });
    currentUser = result.user;
    csrfToken = result.csrfToken;
    updateIdentity();
    await loadStories();
    loginModal.close();
    document.querySelector("#login-form").reset();
    showToast(`¡Bienvenido${currentUser.username ? `, ${currentUser.username}` : ""}!`);
    if (pendingPanel) {
      const panel = pendingPanel;
      pendingPanel = null;
      openDashboard(panel);
    }
  } catch (error) {
    showToast(error.message);
  }
});

document.querySelector("#cover-file").addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  if (!["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 4 * 1024 * 1024) {
    event.target.value = "";
    coverData = null;
    showToast("Usa una portada JPG, PNG o WebP de hasta 4 MB.");
    return;
  }
  try {
    coverData = await fileAsDataUrl(file);
    document.querySelector("#cover-label").textContent = file.name;
    const preview = document.querySelector("#cover-preview");
    preview.src = coverData;
    preview.hidden = false;
  } catch (error) {
    showToast(error.message);
  }
});

document.querySelector("#video-file").addEventListener("change", (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  if (!["video/mp4", "video/webm", "video/quicktime"].includes(file.type) || file.size > 25 * 1024 * 1024) {
    event.target.value = "";
    showToast("Usa un video MP4, WebM o MOV de hasta 25 MB.");
    return;
  }
  document.querySelector("#file-label").textContent = file.name;
});

document.querySelector("#upload-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!requestLogin("creator")) return;
  const form = event.currentTarget;
  const coverFile = document.querySelector("#cover-file").files?.[0];
  const videoFile = document.querySelector("#video-file").files?.[0];
  const keywords = document.querySelector("#story-keywords").value.split(",").map((word) => word.trim()).filter(Boolean);
  const body = {
    title: document.querySelector("#story-title").value.trim(),
    description: document.querySelector("#story-description").value.trim(),
    genre: document.querySelector("#story-category").value,
    keywords,
    acceptedRules: document.querySelector("#accept-rules").checked,
  };
  try {
    if (coverFile) body.coverData = await fileAsDataUrl(coverFile);
    if (videoFile) body.videoData = await fileAsDataUrl(videoFile);
    const result = await api("/api/stories", { method: "POST", body });
    uploadModal.close();
    form.reset();
    coverData = null;
    document.querySelector("#cover-preview").hidden = true;
    document.querySelector("#cover-preview").removeAttribute("src");
    document.querySelector("#cover-label").textContent = "Añade una portada";
    document.querySelector("#file-label").textContent = "Arrastra tu video aquí";
    showToast(result.story.message);
    await loadCreatorPanel();
    selectDashboardTab("creator");
    openModal(dashboardModal);
  } catch (error) {
    const warningCount = error instanceof ApiError ? error.details.warnings : null;
    showToast(warningCount
      ? `${error.message} Amonestaciones registradas: ${warningCount}.`
      : error.message);
    if (warningCount) loadCreatorPanel();
  }
});

document.querySelector("#review-queue").addEventListener("click", (event) => {
  const button = event.target.closest("[data-review-action]");
  if (button) reviewStory(button.dataset.storyId, button.dataset.reviewAction, button);
});

document.querySelector(".hero-art-image").style.backgroundImage =
  `linear-gradient(90deg,rgba(16,17,15,.3),transparent 45%),linear-gradient(0deg,rgba(16,17,15,.58),transparent 45%),url("${createArtwork(["#192336", "#5e685d", "#e5ca92"], 4)}")`;

document.querySelectorAll("#categories .category-chip").forEach((button) => {
  button.dataset.category = button.textContent.trim().startsWith("Todas") ? "Todas" : button.dataset.category;
});

(async () => {
  await loadSession();
  await loadStories();
})();
