import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router-dom";
import MainLayout from "./components/layout/MainLayout";
import LoadingSpinner from "./components/common/LoadingSpinner";
import GitHubAuthGate from "./components/common/GitHubAuthGate";
const Dashboard = lazy(() => import("./pages/Dashboard"));
const CodeReview = lazy(() => import("./pages/CodeReview"));
const AIAssistant = lazy(() => import("./pages/AIAssistant"));
const ReviewHistory = lazy(() => import("./pages/ReviewHistory"));
const Settings = lazy(() => import("./pages/Settings"));
export default function App() {
  return (
    <GitHubAuthGate><Suspense fallback={<LoadingSpinner />}>
      <Routes>
        <Route element={<MainLayout />}>
          <Route index element={<Dashboard />} />
          <Route path="review" element={<CodeReview />} />
          <Route path="assistant" element={<AIAssistant />} />
          <Route path="history" element={<ReviewHistory />} />
          <Route path="settings" element={<Settings />} />
          <Route
            path="*"
            element={
              <div className="empty">
                <h1>Page not found</h1>
                <a href="/">Return to dashboard</a>
              </div>
            }
          />
        </Route>
      </Routes>
    </Suspense></GitHubAuthGate>
  );
}
