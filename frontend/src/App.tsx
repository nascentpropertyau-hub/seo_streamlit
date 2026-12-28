import { Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import { Spinner } from "./components/ui";
import { useAuth } from "./context/AuthContext";
import Audit from "./pages/Audit";
import Backlinks from "./pages/Backlinks";
import Notifications from "./pages/Notifications";
import Reports from "./pages/Reports";
import Dashboard from "./pages/Dashboard";
import Discovery from "./pages/Discovery";
import Keywords from "./pages/Keywords";
import Tasks from "./pages/Tasks";
import Technical from "./pages/Technical";
import Login from "./pages/Login";

export default function App() {
  const { user, loading } = useAuth();
  if (loading) return <Spinner />;
  if (!user) return <Login />;
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="audit" element={<Audit />} />
        <Route path="backlinks" element={<Backlinks />} />
        <Route path="discovery" element={<Discovery />} />
        <Route path="keywords" element={<Keywords />} />
        <Route path="technical" element={<Technical />} />
        <Route path="tasks" element={<Tasks />} />
        <Route path="reports" element={<Reports />} />
        <Route path="notifications" element={<Notifications />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
