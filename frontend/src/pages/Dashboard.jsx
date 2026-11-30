import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  ScanLine,
  Bug,
  ShieldAlert,
  Sparkles,
  Plus,
  FileCode2,
} from "lucide-react";
import { api } from "../services/api";
import StatCard from "../components/dashboard/StatCard";
import ReviewChart from "../components/dashboard/ReviewChart";
import ErrorMessage from "../components/common/ErrorMessage";
import LoadingSpinner from "../components/common/LoadingSpinner";

export default function Dashboard() {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    Promise.all([api.stats(), api.activity(), api.reviews({ limit: 5 })])
      .then(([stats, activity, recent]) => {
        if (live) setData({ stats, activity, recent });
      })
      .catch((e) => {
        if (live) setError(e.message);
      });
    return () => {
      live = false;
    };
  }, []);

  // Severity buckets include every saved finding, not only bugs.
  const issuesFound = data
    ? Object.values(data.stats.severity).reduce((sum, count) => sum + count, 0)
    : 0;
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>AI Code Review Agent</h1>
          <p>Review code. Find issues. Improve faster.</p>
        </div>
        <Link to="/review" className="button">
          <Plus size={18} />
          Start New Review
        </Link>
      </div>
      <ErrorMessage message={error} />
      {!data && !error && <LoadingSpinner label="Loading your dashboard..." />}
      {data && (
        <>
          <div className="stats-grid">
            {[
              ["Total Reviews", data.stats.total_reviews, ScanLine, "blue"],
              ["Issues Found", issuesFound, Bug, "orange"],
              ["Security Issues", data.stats.security, ShieldAlert, "red"],
              ["Suggestions", data.stats.improvements, Sparkles, "purple"],
            ].map(([label, value, icon, color]) => (
              <StatCard key={label} {...{ label, value, icon, color }} />
            ))}
          </div>
          <section className="card recent-card">
            <div className="card-header">
              <h2>Recent Reviews</h2>
              <Link className="text-link" to="/history">
                View All
              </Link>
            </div>
            {data.recent.length ? (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Review Name</th>
                      <th>Language</th>
                      <th>Date</th>
                      <th>Issues Found</th>
                      <th>
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.recent.map((review) => (
                      <tr key={review.id}>
                        <td>
                          <div className="row">
                            <FileCode2 size={18} className="muted" />
                            <strong>{review.title}</strong>
                          </div>
                        </td>
                        <td>
                          <span className="subtle-tag">{review.language}</span>
                        </td>
                        <td>
                          {new Date(review.created_at).toLocaleDateString()}
                        </td>
                        <td>{review.findings.length}</td>
                        <td>
                          <Link
                            className="button secondary small"
                            to={"/history?id=" + review.id}
                          >
                            View Review
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="empty">
                <div className="empty-icon">
                  <FileCode2 size={28} />
                </div>
                <h3>No reviews yet</h3>
                <p>
                  Start a new review to find issues in your code or a pull
                  request.
                </p>
              </div>
            )}
          </section>
          <section className="card activity-card">
            <div className="card-header">
              <h2>Review Activity</h2>
              <span className="subtle-tag">Last 7 days</span>
            </div>
            <ReviewChart data={data.activity} />
          </section>
        </>
      )}
    </>
  );
}
