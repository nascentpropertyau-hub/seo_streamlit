"""Collab Softech look for the signed-in pages."""
import streamlit as st

CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;800&display=swap');
.stApp, .stApp h1, .stApp h2, .stApp h3, .stApp p, .stApp input, .stApp button {font-family:Inter,Arial,sans-serif;}
header[data-testid="stHeader"] {background:#fff; height:75px; border-top:3px solid transparent;
  border-image:linear-gradient(90deg,#0c4ea2,#8fd6a8,#139954) 1; box-shadow:0 2px 14px #0e1b3312;}
header [data-testid="stHeaderLogo"], header img {height:49px; max-width:none;}
.block-container {max-width:1112px; padding-top:96px;}
[data-testid="stForm"], [data-testid="stMetric"] {background:#fff; border-radius:16px; box-shadow:0 8px 24px #0e1b330d;}
[data-testid="stMetricValue"] {font-weight:800;}
.stButton button[kind="primary"], [data-testid="stFormSubmitButton"] button {box-shadow:0 8px 18px #13995433;}
.eyebrow {font-size:13px; font-weight:700; letter-spacing:.16em; color:#596474; text-transform:uppercase;}
.eyebrow b {color:#139954;} .eyebrow i {display:inline-block; width:40px; border-top:1px solid #b9c0cc; margin:0 14px 4px;}
.hero h2 {font-size:clamp(36px,5vw,62px); line-height:1.02; font-weight:800; color:#0e1116; padding:14px 0;}
.hero em {font-style:normal; background:linear-gradient(90deg,#139954,#0c4ea2); -webkit-background-clip:text; color:transparent;}
.hero p {color:#596474; font-size:17px; line-height:1.7;}
.pill {display:inline-block; background:#fff; border:1px solid #e3e6ee; border-radius:99px; padding:8px 16px;
  font-size:14px; font-weight:600; white-space:nowrap; box-shadow:0 8px 20px #0e1b3312;}
.pill:before {content:""; display:inline-block; width:8px; height:8px; border-radius:9px; background:#139954; margin-right:8px;}
.orbit {position:relative; width:370px; height:370px; margin:auto; border:1px dashed #c9d2e0; border-radius:50%;}
.orbit .core {position:absolute; inset:80px; border-radius:50%; background:#fff; box-shadow:0 18px 50px #0c4ea233;
  display:flex; align-items:center; justify-content:center; font-size:56px; font-weight:800; color:#10737a;}
.orbit .pill {position:absolute;}
.st-key-tools {background:radial-gradient(circle at 80% 0,#123a72,#071222 60%); border-radius:24px; padding:34px;}
.st-key-tools .eyebrow, .st-key-tools h3 {color:#fff;} .st-key-tools h3 span {color:#5fdc9e;}
.st-key-tools [data-testid="stColumn"] > div {background:#fff; border-radius:16px; padding:18px; height:100%;}
.st-key-tools p {font-size:14px; color:#596474; min-height:66px;} .st-key-tools strong {color:#0e1116; font-size:17px;}
.st-key-tools h3 {font-size:30px;} .st-key-tools button, .st-key-tools button p {color:#0c4ea2; font-weight:700; min-height:0;}
.foot {background:#071222; color:#c5cede; border-radius:20px; padding:30px 32px; margin-top:40px;
  display:flex; justify-content:space-between; flex-wrap:wrap; gap:16px;}
.foot strong {color:#fff;} .foot a {color:#5fdc9e; font-weight:600;}
@media (max-width:640px) {.orbit {display:none;}}
</style>"""

TOOLS = [("audit", "Website Audit", "Titles, headings, images, links, canonical tags and page speed."),
         ("keywords", "Keyword Tracking", "See where each page ranks on Google and how it moves."),
         ("local", "Local SEO", "Google Maps ranking and business profile checks."),
         ("technical", "Technical SEO", "Index status, sitemaps, robots rules and more.")]


def eyebrow(number: str, text: str) -> None:
    st.html(f'<div class="eyebrow"><b>{number}</b><i></i>{text}</div>')


def hero() -> None:
    """Dashboard introduction and the four tool cards."""
    pages = st.session_state.get("pages")
    if not pages:      # the page is being drawn without the app menu
        return
    left, right = st.columns([11, 9])
    with left:
        st.html('<div class="hero"><span class="pill">SEO workspace</span>'
                "<h2>SEO that <em>grows</em><br>your business.</h2><p>Audit websites, track keyword rankings, "
                "check local results and keep your team's SEO work in one place.</p></div>")
        a, b = st.columns(2)
        if a.button("Run a website audit", type="primary", icon=":material/fact_check:", width="stretch"):
            st.switch_page(pages["audit"])
        if b.button("Check rankings", icon=":material/trending_up:", width="stretch"):
            st.switch_page(pages["keywords"])
    spots = [("Website Audit", 22, 220), ("Keywords", 90, -30), ("Local SEO", 180, 300),
             ("Backlinks", 298, -10), ("Technical SEO", 320, 220)]
    pills = "".join(f'<span class="pill" style="top:{t}px;left:{x}px">{n}</span>' for n, t, x in spots)
    right.html(f'<div class="orbit"><div class="core">SEO</div>{pills}</div>')
    with st.container(key="tools"):
        eyebrow("02", "What you can do")
        st.html("<h3>Four tools. <span>One place for all your SEO.</span></h3>")
        for column, (key, name, text) in zip(st.columns(4), TOOLS):
            with column:
                st.markdown(f"**{name}**\n\n{text}")
                if st.button("Open", key=f"open_{key}", type="tertiary", icon=":material/arrow_forward:"):
                    st.switch_page(pages[key])


def footer() -> None:
    st.html('<div class="foot"><div><strong>Collab Softech</strong><br>Software that grows your business.</div>'
            '<div>SEO Smart Automation<br><a href="https://collabsoftech.com">collabsoftech.com</a></div></div>')
