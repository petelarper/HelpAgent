try { const t = localStorage.getItem("ha_theme"); if (t) document.documentElement.dataset.theme = t; } catch {}
// Sign-in form: posts the password and optional code, then goes to the console on success.
// Messages come from the server as plain text and are shown with textContent only.
const form = document.getElementById("form");
const go = document.getElementById("go");
const error = document.getElementById("error");

form.addEventListener("submit", async event => {
  event.preventDefault();
  error.textContent = "";
  go.disabled = true;
  try {
    const r = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Help": "1" },
      credentials: "same-origin",
      body: JSON.stringify({ password: form.password.value, code: form.code.value })
    });
    if (r.ok) { location.href = "/"; return; }
    const data = await r.json().catch(() => ({}));
    error.textContent = data.error || "Sign-in failed. Try again.";
  } catch (e) {
    error.textContent = "Could not reach the server. Check the connection and try again.";
  }
  go.disabled = false;
  form.password.select();
});
