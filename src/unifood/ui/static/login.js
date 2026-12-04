const API = "/api/v1";
const ALLOWED_DESTINATIONS = new Set([
  "/student/dashboard",
  "/cashier/dashboard",
  "/kitchen/dashboard",
  "/delivery/dashboard",
  "/business/dashboard",
  "/platform/dashboard",
  "/context/select",
  "/forbidden",
]);

const form = document.getElementById("login-form");
const submitButton = document.getElementById("login-submit");
const feedback = document.getElementById("login-feedback");

function showFeedback(message, kind = "error") {
  feedback.textContent = message || "";
  feedback.dataset.kind = message ? kind : "";
}

function destinationFromServer(path) {
  return typeof path === "string" && ALLOWED_DESTINATIONS.has(path) ? path : null;
}

async function checkExistingSession() {
  try {
    const response = await fetch(`${API}/auth/me`, { credentials: "same-origin" });
    if (!response.ok) return;
    const user = await response.json();
    if (user.role === "student") {
      window.location.replace("/estudiantes/");
      return;
    }
    const destination = destinationFromServer(user.redirect_path);
    if (destination && destination !== window.location.pathname) {
      window.location.replace(destination);
    }
  } catch {
    showFeedback("No se pudo comprobar la sesión actual. Puedes intentar iniciar sesión.", "warning");
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  showFeedback("");
  if (!form.reportValidity()) return;
  const email = document.getElementById("login-email").value.trim();
  const password = document.getElementById("login-password").value;
  submitButton.disabled = true;
  submitButton.textContent = "Verificando acceso…";
  try {
    const response = await fetch(`${API}/auth/login`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password, portal: "staff" }),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = result.detail || "No se pudo iniciar sesión.";
      if (response.status === 429) throw new Error("Demasiados intentos. Espera y vuelve a intentarlo.");
      throw new Error(detail);
    }
    const destination = destinationFromServer(result.user?.redirect_path);
    if (!destination) throw new Error("El servidor no devolvió un espacio de acceso reconocido.");
    document.getElementById("login-password").value = "";
    window.location.assign(destination);
  } catch (error) {
    showFeedback(error.message || "No se pudo iniciar sesión.");
    submitButton.disabled = false;
    submitButton.textContent = "Iniciar sesión";
  }
});

const query = new URLSearchParams(window.location.search);
if (query.get("expired") === "1") {
  showFeedback("Tu sesión venció. Inicia sesión para continuar.", "warning");
} else if (query.get("logged_out") === "1") {
  showFeedback("Sesión cerrada correctamente.", "success");
}
checkExistingSession();
