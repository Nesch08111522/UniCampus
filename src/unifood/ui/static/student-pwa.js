const installButton = document.getElementById("install-app-button");
const iosHelp = document.getElementById("ios-install-help");
const networkStatus = document.getElementById("pwa-network-status");
let pendingInstall = null;

function updateNetworkStatus() {
  if (!networkStatus) return;
  networkStatus.hidden = navigator.onLine;
  networkStatus.textContent = navigator.onLine
    ? ""
    : "Estás sin conexión. La app puede abrir su estructura, pero los menús y pedidos necesitan internet.";
}

window.addEventListener("online", updateNetworkStatus);
window.addEventListener("offline", updateNetworkStatus);
updateNetworkStatus();

const isStudentPortal = window.location.pathname.startsWith("/estudiantes/");
const isStandalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
const isAppleMobile = /iphone|ipad|ipod/i.test(navigator.userAgent);
if (iosHelp && isStudentPortal && isAppleMobile && !isStandalone) iosHelp.hidden = false;

if (isStudentPortal && "serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("/estudiantes/service-worker.js", { scope: "/estudiantes/" })
    .catch(() => {
      if (networkStatus) {
        networkStatus.hidden = false;
        networkStatus.textContent = "No se pudo preparar la app instalable. Actualiza la página con conexión.";
      }
    });
}

window.addEventListener("beforeinstallprompt", (event) => {
  if (!isStudentPortal || isStandalone) return;
  event.preventDefault();
  pendingInstall = event;
  if (installButton) installButton.hidden = false;
});

installButton?.addEventListener("click", async () => {
  if (!pendingInstall) return;
  pendingInstall.prompt();
  await pendingInstall.userChoice;
  pendingInstall = null;
  installButton.hidden = true;
});

window.addEventListener("appinstalled", () => {
  pendingInstall = null;
  if (installButton) installButton.hidden = true;
});
