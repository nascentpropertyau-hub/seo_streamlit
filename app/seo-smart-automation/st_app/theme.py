"""Look of the signed-in pages: large logo, left menu, light and dark.

Streamlit sets `color-scheme` to light or dark, so `light-dark(a, b)` follows the switch by itself."""
import streamlit as st

CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
.stApp, .stApp h1, .stApp h2, .stApp h3, .stApp p, .stApp input, .stApp button {font-family:Inter,Arial,sans-serif;}
.block-container, [data-testid="stMainBlockContainer"] {max-width:1180px; padding-top:3.5rem;}
header[data-testid="stHeader"] {background:transparent;}

/* menu */
[data-testid="stSidebar"] {width:248px !important; border-right:1px solid light-dark(#e5e5e5,#1b2a47);
  background:linear-gradient(light-dark(#fafafa,#0b2346), light-dark(#fafafa,#061122));}
[data-testid="stSidebarHeader"] {height:auto; padding:18px 10px 6px; align-items:flex-start;}
[data-testid="stSidebarLogo"] {height:56px !important; max-width:none; width:auto; background:#fff;
  border-radius:12px; padding:4px 6px; box-sizing:content-box; margin:0;}
[data-testid="stHeaderLogo"] {height:40px !important; max-width:none; background:#fff; border-radius:8px; padding:2px 6px;}
[class*="st-key-nav_"] a {padding:11px 14px; border-radius:12px; gap:12px; background:transparent;}
[class*="st-key-nav_"] a:hover {background:light-dark(#eeeeee,#16294a);}
.st-key-nav_active a, .st-key-nav_active a:hover {
  background:linear-gradient(90deg, light-dark(#111111,#0f7a43), light-dark(#111111,#0c4ea2));}
.st-key-nav_active a * {color:#fff !important; font-weight:700;}
.st-key-theme_switch {margin-top:1.5rem;}
.st-key-theme_switch button {width:100%; background:transparent; border:1px solid light-dark(#d4d4d4,#2b3853);
  color:inherit; border-radius:10px; padding:9px; cursor:pointer; font:500 14px Inter,Arial,sans-serif;}

[data-testid="stTabs"] [aria-selected="true"] p {color:light-dark(#111111,#6ee7a0);}

/* assistant panel: stays in view while the page scrolls */
[data-testid="stColumn"]:has(.st-key-assistant) > div {position:sticky; top:3.5rem;}
[data-testid="stColumn"]:has(.st-key-assistant) {align-self:stretch;}

@media (max-width:640px) {[data-testid="stColumn"]:has(.st-key-assistant) {order:-1;}
  [data-testid="stColumn"]:has(.st-key-assistant) > div {position:static;}}

/* cards */
[data-testid="stForm"], [data-testid="stMetric"], [data-testid="stExpander"] details {
  background:light-dark(#ffffff,#131c30); border-color:light-dark(#e5e5e5,#243049); border-radius:8px;}
[data-testid="stMetricValue"] {font-weight:700;}
[data-testid="stMain"] h1 {font-size:32px; font-weight:700;}

/* while switching: keep the menu out of sight and change colours in one step */
body.cs-switching [data-testid="stMainMenuPopover"] {opacity:0 !important;}
body.cs-switching * {transition:none !important;}
</style>"""

# Presses Streamlit's own Light / Dark menu item, so switching never reloads the page or signs you out.
SWITCH = """<button id="cs-theme" type="button">◐ Light / Dark</button>
<script>
(() => {
  const find = (id) => document.querySelector('[data-testid="' + id + '"]');
  // Runs `then` as soon as the element exists (no fixed wait). Gives up after one second.
  const when = (id, then, fail) => {
    if (find(id)) return then(find(id));
    const seen = new MutationObserver(() => {
      if (find(id)) { seen.disconnect(); clearTimeout(timer); then(find(id)); }
    });
    seen.observe(document.body, {childList: true, subtree: true});
    const timer = setTimeout(() => { seen.disconnect(); fail(); }, 1000);
  };
  document.getElementById("cs-theme").onclick = () => {
    const body = document.body;
    const menu = document.querySelector('[data-testid="stMainMenu"] button');
    if (!menu || body.classList.contains("cs-switching")) return;
    const dark = getComputedStyle(document.querySelector(".stApp")).colorScheme.includes("dark");
    const done = () => {
      if (menu.getAttribute("aria-expanded") === "true") menu.click();
      // Stay hidden until the menu has really gone, so it never flashes.
      const gone = () => find("stMainMenuPopover") ? requestAnimationFrame(gone) : body.classList.remove("cs-switching");
      requestAnimationFrame(gone);
    };
    body.classList.add("cs-switching");
    menu.click();
    when("stMainMenuItem-theme-" + (dark ? "Light" : "Dark"), (item) => { item.click(); done(); }, done);
  };
})();
</script>"""


def switch() -> None:
    with st.container(key="theme_switch"):
        st.html(SWITCH, unsafe_allow_javascript=True)
