import altair as alt
import pandas as pd
import streamlit as st

from st_app import api, ui


def usd(n: float) -> str:
    return f"${n:.3f}" if n < 1 else f"${n:.2f}"


@st.fragment(run_every=2)
def _progress(run_id: str) -> None:
    run = ui.load(api.get, f"/rank-runs/{run_id}")
    if run["status"] not in ("queued", "running"):
        st.rerun()
    done = run["done"] + run["failed"]
    st.progress(done / run["total"] if run["total"] else 0.0, text=f"Checking rankings: {done} of {run['total']} done")


def _position(r: dict) -> str:
    if r["position"] is not None:
        return str(r["position"])
    return {"not_found": f"Not in top {r['depth'] or ''}", "dropped_out": "Dropped out", "never_checked": "Not checked yet"}.get(r["status"], "—")


def _change(r: dict) -> str:
    if r["status"] == "entered":
        return "▲ new"
    if r["status"] == "dropped_out":
        return "▼ out"
    if not r["change"]:
        return "–"
    return f"▲ {r['change']}" if r["change"] > 0 else f"▼ {-r['change']}"


def _rankings(client_id: str, data: dict, status: dict, running: bool) -> None:
    s, rows = data["summary"], data["items"]
    ui.metrics([("Tracked", s["tracked"], f"{s['checked']} checked"), ("Top 3", s["top3"]), ("Top 10", s["top10"]),
                ("Average position", s["avg_position"], f"{s['not_found']} not found"),
                ("Improved / declined", f"{s['improved']} / {s['declined']}")], per_row=5)
    if not rows:
        st.info("No keywords tracked for this client yet. Use the Add keywords tab.")
        return
    ui.table([{"Keyword": r["keyword"], "Position": _position(r), "Change": _change(r), "Best": r["best_position"],
               "Volume": r["search_volume"], "Checked": ui.when(r["last_checked_at"]), "Location": r["location"], "Device": r["device"],
               "Domain": r["target_domain"], "Ranking page": r["ranking_url"] or "", "State": ("active" if r["is_active"] else "paused") + (" · DEMO" if r["is_demo"] else "")}
              for r in rows])
    names = {r["id"]: f"{r['keyword']} · {r['location']} · {r['device']}" for r in rows}
    st.session_state["kw_selected"] = [i for i in st.session_state.get("kw_selected", []) if i in names]
    selected = st.multiselect("Keywords to check (leave empty for all active)", list(names), format_func=names.get, key="kw_selected")
    ids = selected or None
    cols = st.columns(2)
    if cols[0].button("Check rankings", type="primary", disabled=running):
        try:
            est = api.post(f"/clients/{client_id}/keywords/check", {"dry_run": True, "keyword_ids": ids})
        except api.ApiError as exc:
            ui.fail(exc)
        else:
            st.session_state["kw_estimate"] = {**est, "client_id": client_id, "ids": ids}
    if cols[1].button("Refresh search volume", disabled=not status["configured"] or status["provider"] == "serpapi",
                      help="Search volume needs DataForSEO; SerpApi does not provide it."):
        try:
            r = api.post(f"/clients/{client_id}/keywords/volumes")
        except api.ApiError as exc:
            ui.fail(exc)
        else:
            ui.flash(f"Search volume updated for {r['updated']} keyword(s); {r['no_data']} had no data. Cost {usd(r['cost_usd'])}.")
            st.rerun()
    est = st.session_state.get("kw_estimate")
    if est and est["client_id"] == client_id and est["ids"] == ids:
        with st.container(border=True):
            if est["provider"] == "serpapi":
                searches = est["keywords"] * -(-est["depth"] // 10)
                st.markdown(f"Checking **{est['keywords']}** keyword(s) to the top **{est['depth']}** will use up to "
                            f"**{searches}** SerpApi searches.")
            else:
                st.markdown(f"Checking **{est['keywords']}** keyword(s) to the top **{est['depth']}** will cost about "
                        f"**{ui.md(usd(est['estimated_cost_usd']))}** (estimate). Budget left this month: {ui.md(usd(est['remaining_usd']))}.")
            yes, no = st.columns(2)
            if yes.button("Confirm and check", type="primary", disabled=not est["configured"]):
                st.session_state.pop("kw_estimate")
                ui.attempt(lambda: api.post(f"/clients/{client_id}/keywords/check", {"keyword_ids": ids}))
            if no.button("Cancel"):
                st.session_state.pop("kw_estimate")
                st.rerun()
    else:
        st.caption("You will see the cost before anything is used.")

    st.subheader("History and actions")
    chosen = ui.pick("Keyword", names, "kw_pick", none="Select a keyword")
    if not chosen:
        return
    row = next(r for r in rows if r["id"] == chosen)
    cols = st.columns(2)
    if cols[0].button("Pause" if row["is_active"] else "Resume"):
        ui.attempt(lambda: api.patch(f"/keywords/{chosen}", {"is_active": not row["is_active"]}))
    with cols[1].popover("Delete"):
        st.write("This deletes the keyword and all of its ranking history.")
        if st.button("Delete permanently", key=f"kwdel_{chosen}"):
            ui.attempt(lambda: api.delete(f"/keywords/{chosen}"), "Keyword deleted.")
    hist = ui.load(api.get, f"/keywords/{chosen}/history")
    if not hist["points"]:
        st.caption("No checks yet.")
        return
    points = []
    for p in hist["points"]:
        for domain, pos in {hist["target_domain"]: p["position"], **p["competitors"]}.items():
            points.append({"date": p["checked_at"], "domain": domain, "position": pos})
    st.altair_chart(alt.Chart(pd.DataFrame(points)).mark_line(point=True).encode(
        x="date:T", y=alt.Y("position:Q", scale=alt.Scale(reverse=True, zero=False)), color="domain:N",
        tooltip=["domain", "position", "date:T"]), width="stretch")
    st.caption("Position 1 is the top. A missing point means not found in the checked depth.")


def _competitors(client_id: str, has_checks: bool) -> None:
    def add(domain):
        ui.attempt(lambda: api.post(f"/clients/{client_id}/competitors", {"domain": domain}), "Competitor added.")

    with st.form("add_comp", clear_on_submit=True):
        domain = st.text_input("Competitor domain", placeholder="competitor.com")
        if st.form_submit_button("Add competitor") and domain.strip():
            add(domain.strip())
    st.caption("Competitors cost nothing extra: they are read from results already fetched.")
    rows = ui.load(api.get, f"/clients/{client_id}/competitors")
    ui.table([{"Competitor": c["domain"], "Keywords found": f"{c['found']} / {c['keywords_compared']}" if c["keywords_compared"] else "not compared yet",
               "Average position": c["avg_position"], "Ahead of client": c["ahead_of_client"], "Behind client": c["behind_client"]}
              for c in rows], "No competitors added yet.")
    if rows:
        gone = ui.pick("Remove a competitor", ui.options(rows, "domain"), "comp_pick", none="Select")
        if gone and st.button("Remove"):
            ui.attempt(lambda: api.delete(f"/competitors/{gone}"), "Competitor removed.")
    st.markdown("**Suggested competitors**")
    if not has_checks:
        st.caption("Run a ranking check first; suggestions come from the real top-10 results.")
        return
    for s in ui.load(api.get, f"/clients/{client_id}/competitors/suggestions")[:12]:
        if st.button(f"+ {s['domain']} ({s['keywords']} keywords, average {s['avg_position']})", key=f"sugc_{s['domain']}"):
            add(s["domain"])


def _add(client_id: str) -> None:
    loc = st.session_state.setdefault("kw_loc", {"code": 2840, "name": "United States"})
    q = st.text_input("Search a location", key="loc_q", max_chars=60)
    manual = False
    if len(q.strip()) >= 2:
        try:
            found = api.get("/keywords/locations", q=q.strip())
        except api.ApiError as exc:
            ui.fail(exc)
            manual = True
        else:
            manual = not found["configured"]
            hits = {h["code"]: h for h in found["items"]}
            if hits:
                code = ui.pick("Matches", {c: h["name"] for c, h in hits.items()}, "loc_hit", none="Select a location")
                if code:
                    loc = st.session_state["kw_loc"] = hits[code]
    if manual or st.checkbox("Enter a location code manually"):
        cols = st.columns(2)
        loc = {"code": int(cols[0].number_input("Location code", min_value=1, value=loc["code"])),
               "name": cols[1].text_input("Location name", value=loc["name"])}
        st.session_state["kw_loc"] = loc
    st.caption(f"Location: {ui.md(loc['name'])} (code {loc['code']})")
    with st.form("add_kw"):
        text = st.text_area("Keywords (one per line, up to 80 characters and 10 words each)", key="kw_text")
        cols = st.columns(3)
        device = cols[0].selectbox("Device", ["desktop", "mobile"])
        lang = cols[1].text_input("Language code", "en", max_chars=10)
        target = cols[2].text_input("Domain to track (optional)", help="Needed only if the client has more than one website.")
        if st.form_submit_button("Add keywords", type="primary"):
            try:
                r = api.post(f"/clients/{client_id}/keywords", {
                    "keywords": text, "location_code": loc["code"], "location_name": loc["name"], "language_code": lang,
                    "device": device, "target_domain": target.strip() or None})
            except api.ApiError as exc:
                ui.fail(exc)
                return
            if r["invalid"]:
                st.error(ui.md(f"{len(r['invalid'])} not added: " + "; ".join(f"“{i['keyword'][:30]}” ({i['error']})" for i in r["invalid"][:3])))
            if r["created"] or not r["invalid"]:
                message = f"Added {len(r['created'])} keyword(s), skipped {len(r['duplicates'])} already tracked."
                if r["invalid"]:
                    st.success(message)
                else:
                    ui.flash(message)
                    st.session_state.pop("kw_text", None)
                    st.rerun()


def render() -> None:
    st.caption("Real Google positions. A keyword not found in the checked depth is shown as not found, never guessed.")
    status = ui.load(api.get, "/keywords/status")
    clients = ui.options(ui.load(api.get, "/clients"))
    if not status["configured"]:
        st.warning("Ranking checks are off. An admin can add SERPAPI_API_KEY in the app secrets, then reboot. "
                   "You can still add keywords.")
    if status["provider"] == "serpapi":
        left = status["searches_left"]
        st.caption("Using SerpApi. " + (f"Searches left: {left}." if left is not None
                                        else "Could not read the searches left; check the key."))
    else:
        budget = status["monthly_budget_usd"]
        st.progress(min(1.0, status["month_spend_usd"] / budget) if budget else 0.0,
                    text=ui.md(f"Spend this month: {usd(status['month_spend_usd'])} of {usd(budget)} budget"))
    if not clients:
        st.info("You are not assigned to any client yet.")
        return
    client_id = ui.client(clients)
    if not client_id:
        st.info("Choose a client in the menu to see its keywords.")
        return
    data = ui.load(api.get, f"/clients/{client_id}/keywords")
    run = ui.load(api.get, f"/clients/{client_id}/rank-runs/latest")
    running = bool(run and run["status"] in ("queued", "running"))
    if running:
        _progress(run["id"])
    elif run:
        st.caption(ui.md(f"Last check: {run['status']}. {run['done']} checked, {run['failed']} failed or skipped, "
                         f"cost {usd(run['cost_usd'])}. {run['error'] or ''}"))
    names = ["Rankings", "Competitors", "Add keywords"] + (["Usage"] if ui.is_staff() else [])
    tabs = ui.tabs(names, "kw_tabs")
    with tabs[0]:
        _rankings(client_id, data, status, running)
    with tabs[1]:
        _competitors(client_id, any(r["status"] != "never_checked" for r in data["items"]))
    with tabs[2]:
        _add(client_id)
    if len(tabs) > 3:
        with tabs[3]:
            u = ui.load(api.get, "/keywords/usage")
            ui.metrics([("Spent this month", usd(u["month_spend_usd"])), ("Budget", usd(u["monthly_budget_usd"])),
                        ("Remaining", usd(u["remaining_usd"]))], per_row=3)
            ui.table([{"When": ui.when(r["at"]), "Call": r["endpoint"], "Cost": usd(r["cost"]),
                       "Result": "OK" if r["ok"] else r["detail"] or "Failed"} for r in u["recent"]], "No paid calls yet.")
