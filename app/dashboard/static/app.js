document.addEventListener("change", (e) => { if (e.target.matches("[data-autosubmit]")) e.target.form.submit(); });
document.addEventListener("submit", (e) => { const q = e.target.dataset.confirm; if (q && !confirm(q)) e.preventDefault(); });
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-copy]");
  if (!b) return;
  await navigator.clipboard.writeText(b.dataset.copy);
  b.textContent = "Copiado!";
});
document.addEventListener("error", (e) => { if (e.target.matches?.("[data-hide-error]")) e.target.remove(); }, true);
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js");
