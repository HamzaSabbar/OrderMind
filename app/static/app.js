const menu = document.querySelector("#menu");
const sidebar = document.querySelector("#sidebar");
const workspace = document.querySelector(".workspace");
const mobile = matchMedia("(max-width: 850px)");

function navigation(open) {
  document.body.classList.toggle("nav-open", open);
  menu.setAttribute("aria-expanded", String(open));
  sidebar.inert = !open;
  workspace.inert = mobile.matches && open;
}
mobile.addEventListener("change", () => navigation(!mobile.matches));
navigation(!mobile.matches);
menu.onclick = () => {
  navigation(sidebar.inert);
  if (mobile.matches) sidebar.querySelector("[aria-current]").focus();
};
function closeMenu() {
  navigation(false);
  menu.focus();
}
document.querySelector("#shade").onclick = closeMenu;
document.querySelector("#hide-menu").onclick = closeMenu;
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && mobile.matches && !sidebar.inert &&
      !document.querySelector("dialog[open]")) closeMenu();
});

document.querySelectorAll("[data-metric]").forEach(button => {
  button.onclick = () => {
    document.querySelectorAll("[data-metric]").forEach(item => {
      item.setAttribute("aria-pressed", String(item === button));
      document.getElementById(item.dataset.metric + "-plot").hidden = item !== button;
    });
  };
});

document.querySelectorAll("[data-open]").forEach(button => {
  button.onclick = () => {
    if (mobile.matches && !sidebar.inert) closeMenu();
    const dialog = document.getElementById(button.dataset.open);
    dialog.showModal();

    if (dialog.id === "health") checkHealth();
  };
});
document.querySelectorAll("[data-row]").forEach(row => {
  row.onclick = event => {
    if (!event.target.closest("button") && !window.getSelection().toString()) {
      row.querySelector("button").click();
    }
  };
});
document.querySelectorAll("dialog").forEach(dialog => {
  dialog.querySelector("[data-close]").onclick = () => dialog.close();
  dialog.onclick = event => {
    if (event.target === dialog && !dialog.matches(":hover")) dialog.close();
  };
});

const recheck = document.querySelector("#recheck");
async function checkHealth() {
  if (recheck.disabled) return;
  const checks = document.querySelector("#checks");
  const signal = document.querySelector("#signal");
  const label = document.querySelector("#health-label");
  recheck.disabled = true;
  checks.textContent = "Checking services…";
  try {
    const response = await fetch("/health", {cache: "no-store", signal: AbortSignal.timeout(15000)});
    const data = await response.json();
    checks.textContent = Object.entries(data.checks).map(([name, ok]) =>
      name[0].toUpperCase() + name.slice(1) + (ok ? " available" : " unavailable")
    ).join(" · ");
    label.textContent = response.ok ? "Services online" : "Check services";
    signal.className = response.ok ? "ACCEPT" : "REVIEW";
  } catch {
    signal.className = "REJECT";
    label.textContent = "Status unknown";
    checks.textContent = "Cannot reach OrderMind. Check the local launcher.";
  } finally {
    recheck.disabled = false;
  }
}
recheck.onclick = checkHealth;
checkHealth();
