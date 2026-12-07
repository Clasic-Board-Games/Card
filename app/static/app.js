// Autocomplete (local catalog + Scryfall's /cards/autocomplete)
const ac = document.getElementById("ac"), list = document.getElementById("ac-list");
let acTimer;
function wireAutocomplete(input) {
  input.addEventListener("input", () => {
    clearTimeout(acTimer);
    const q = input.value.trim();
    if (q.length < 2) return;
    acTimer = setTimeout(async () => {
      const names = await (await fetch("/api/autocomplete?q=" + encodeURIComponent(q))).json();
      list.innerHTML = names.map(n => `<option value="${n.replace(/"/g, "&quot;")}">`).join("");
    }, 200);
  });
}
if (ac) {
  wireAutocomplete(ac);
  ac.addEventListener("change", () => { if (ac.value) ac.form.submit(); });
}
document.querySelectorAll("input[list=ac-list]:not(#ac)").forEach(wireAutocomplete);

// Quick +/- ownership buttons on card grids
document.addEventListener("click", async (e) => {
  const b = e.target.closest(".qty button");
  if (!b) return;
  e.preventDefault();
  const box = b.closest(".qty");
  const r = await fetch(`/api/cards/${box.dataset.id}/add?n=${b.dataset.n}`, { method: "POST" });
  if (!r.ok) return;
  const d = await r.json();
  box.querySelector("b").textContent = d.qty;
  box.closest(".card").classList.toggle("owned", d.qty + d.foil_qty > 0);
});

// Rulings, fetched from Scryfall when opened
const rul = document.getElementById("rulings");
if (rul) rul.addEventListener("toggle", async () => {
  if (!rul.open || rul.dataset.loaded) return;
  rul.dataset.loaded = 1;
  const box = rul.querySelector("div");
  const data = await (await fetch(`/cards/${rul.dataset.id}/rulings`)).json();
  if (data.error) { box.textContent = data.error; return; }
  box.className = "";
  box.innerHTML = data.length ? "<ul>" + data.map(r => `<li><b>${r.published_at}</b>: ${r.comment.replace(/</g, "&lt;")}</li>`).join("") + "</ul>" : "<p class='muted'>No rulings.</p>";
});

// Live job status on the home page
const jobsBody = document.getElementById("jobs-body");
if (jobsBody) {
  let wasRunning = false;
  setInterval(async () => {
    const jobs = await (await fetch("/api/jobs")).json();
    const running = jobs.some(j => j.status === "running" || j.status === "queued");
    jobsBody.innerHTML = jobs.slice(0, 8).map(j =>
      `<tr class="st-${j.status}"><td>${j.kind} ${j.arg || ""}</td><td>${j.status}</td><td>${j.progress || ""}${j.error ? " — " + j.error : ""}</td></tr>`).join("") || "<tr><td class='muted'>No jobs yet.</td></tr>";
    if (wasRunning && !running) location.reload();
    wasRunning = running;
  }, 2000);
}

// Card image preview on hover (collection table)
let prev;
document.addEventListener("mouseover", (e) => {
  const a = e.target.closest(".hover-img");
  if (!a) return;
  prev = prev || Object.assign(document.createElement("img"), { id: "hover-preview" });
  prev.src = a.dataset.img; document.body.appendChild(prev);
});
document.addEventListener("mousemove", (e) => { if (prev && prev.isConnected) { prev.style.left = (e.clientX + 20) + "px"; prev.style.top = Math.max(10, e.clientY - 150) + "px"; } });
document.addEventListener("mouseout", (e) => { if (prev && e.target.closest(".hover-img")) prev.remove(); });

// Set page: refresh when its import/image job finishes
const jobTag = document.querySelector("[data-job]");
if (jobTag && /running|queued/.test(jobTag.textContent)) {
  const t = setInterval(async () => {
    const j = (await (await fetch("/api/jobs")).json()).find(x => String(x.id) === jobTag.dataset.job);
    if (!j) return;
    jobTag.textContent = `Last job: ${j.kind} – ${j.status} ${j.progress || ""}`;
    if (j.status !== "running" && j.status !== "queued") { clearInterval(t); location.reload(); }
  }, 2000);
}

// Card page: switch between standard and no-border images
document.querySelectorAll(".style-toggle button").forEach(b => b.addEventListener("click", () => {
  document.querySelectorAll(".style-toggle button").forEach(x => x.classList.toggle("ghost", x !== b));
  document.querySelectorAll(".card-img").forEach(img => { img.src = img.dataset.base + "?style=" + b.dataset.style; });
}));

// Card pack form: combine "which cards" and "style"
const packForm = document.getElementById("pack-form");
if (packForm) packForm.addEventListener("submit", (e) => {
  const what = document.getElementById("pack-what").value, style = document.getElementById("pack-style").value;
  if (what === "all" && !confirm("Build a pack of every card in the catalog? Missing images are downloaded first, which can take hours.")) { e.preventDefault(); return; }
  document.getElementById("pack-arg").value = what + "|" + style;
});
