"""Users, clients and client assignments, using the existing admin endpoints and their permissions."""
import streamlit as st

from st_app import api, ui

ROLES = ["employee", "manager", "admin"]


def render() -> None:
    if not ui.is_staff():
        st.error("You do not have permission for this page.")
        return
    st.title("Administration")
    is_admin = ui.user()["role"] == "admin"
    users = ui.load(api.get, "/users")
    clients = ui.load(api.get, "/clients")
    people, companies, access = ui.tabs(["Users", "Clients", "Client access"], "admin_tabs")
    with people:
        ui.table([{"Name": u["name"], "Email": u["email"], "Role": u["role"], "Active": u["is_active"]} for u in users])
        if not is_admin:
            st.caption("Only administrators can add or change users.")
        else:
            with st.expander("Add a user"), st.form("add_user"):
                name = st.text_input("Name", key="au_name", max_chars=120)
                email = st.text_input("Email", key="au_email")
                password = st.text_input("Temporary password (at least 10 characters)", type="password", key="au_pw")
                role = st.selectbox("Role", ROLES)
                if st.form_submit_button("Create user", type="primary"):
                    try:
                        api.post("/users", {"name": name, "email": email.strip(), "password": password, "role": role})
                    except api.ApiError as exc:
                        ui.fail(exc)
                    else:
                        for key in ("au_name", "au_email", "au_pw"):
                            st.session_state.pop(key, None)
                        ui.flash("User created.")
                        st.rerun()
            chosen = ui.pick("Change a user", {u["id"]: f"{u['name']} ({u['email']})" for u in users}, "adm_user", none="Select a user")
            if chosen:
                u = next(x for x in users if x["id"] == chosen)
                with st.form(f"edit_user_{chosen}"):
                    name = st.text_input("Name", u["name"], max_chars=120)
                    role = st.selectbox("Role", ROLES, index=ROLES.index(u["role"]))
                    active = st.checkbox("Account is active", u["is_active"])
                    if st.form_submit_button("Save"):
                        ui.attempt(lambda: api.patch(f"/users/{chosen}", {"name": name, "role": role, "is_active": active}), "User saved.")
    with companies:
        ui.table([{"Client": c["name"], "Demo": c["is_demo"], "Added": ui.when(c["created_at"], True)} for c in clients], "No clients yet.")
        with st.form("adm_client", clear_on_submit=True):
            name = st.text_input("New client name", max_chars=160)
            if st.form_submit_button("Add client"):
                ui.attempt(lambda: api.post("/clients", {"name": name}), "Client added.")
    with access:
        st.caption("Employees only see the clients assigned to them. Managers and administrators see all clients.")
        if not clients:
            st.info("Add a client first.")
            return
        with st.form("assign"):
            client_id = ui.pick("Client", ui.options(clients), "as_client")
            user_id = ui.pick("Employee", {u["id"]: f"{u['name']} ({u['email']})" for u in users
                                           if u["role"] == "employee" and u["is_active"]}, "as_user", none="Select an employee")
            if st.form_submit_button("Assign"):
                if not user_id:
                    st.error("Choose an employee.")
                else:
                    ui.attempt(lambda: api.post(f"/clients/{client_id}/assignments", {"user_id": user_id}), "Access granted.")
