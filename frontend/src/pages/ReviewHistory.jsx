import { useEffect, useState } from "react";
import { useSearchParams, Link } from "react-router-dom";
import { Search, Trash2, Download, History, X } from "lucide-react";
import { api, downloadReview } from "../services/api";
import { languages } from "../components/review/ReviewForm";
import ReviewResults from "../components/review/ReviewResults";
import ErrorMessage from "../components/common/ErrorMessage";
import LoadingSpinner from "../components/common/LoadingSpinner";
const PAGE_SIZE = 20;
export default function ReviewHistory() {
  const [reviews, setReviews] = useState([]);
  const [query, setQuery] = useState("");
  const [language, setLanguage] = useState("");
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState(null);
  const [params, setParams] = useSearchParams();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let live = true;
    setBusy(true);
    setError("");
    api
      .reviews({
        search: query,
        language,
        limit: PAGE_SIZE + 1,
        offset: page * PAGE_SIZE,
      })
      .then((r) => live && setReviews(r))
      .catch((e) => live && setError(e.message))
      .finally(() => live && setBusy(false));
    return () => {
      live = false;
    };
  }, [query, language, page, refresh]);
  useEffect(() => {
    let live = true;
    const id = params.get("id");
    setSelected(null);
    if (id)
      api
        .review(id)
        .then((r) => live && setSelected(r))
        .catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [params]);
  async function remove(review) {
    if (!window.confirm(`Delete â€œ${review.title}â€? This cannot be undone.`))
      return;
    try {
      await api.deleteReview(review.id);
      if (selected?.id === review.id) setParams({});
      if (reviews.length === 1 && page > 0) setPage(page - 1);
      else setRefresh((v) => v + 1);
    } catch (e) {
      setError(e.message);
    }
  }
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Review History</h1>
          <p>Find and revisit your saved reviews.</p>
        </div>
      </div>
      <ErrorMessage message={error} />
      <div className="card">
        <div className="history-filters">
          <div className="search-field">
            <Search size={18} />
            <input
              aria-label="Search reviews"
              placeholder="Search titles and summariesâ€¦"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setPage(0);
              }}
            />
          </div>
          <select
            aria-label="Filter by language"
            value={language}
            onChange={(e) => {
              setLanguage(e.target.value);
              setPage(0);
            }}
          >
            <option value="">All languages</option>
            {[...languages, "multiple"].map((l) => (
              <option key={l}>{l}</option>
            ))}
          </select>
        </div>
        {busy ? (
          <LoadingSpinner />
        ) : reviews.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Review Name</th>
                  <th>Language</th>
                  <th>Date</th>
                  <th>Issues Found</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {reviews.slice(0, PAGE_SIZE).map((r) => (
                  <tr key={r.id}>
                    <td>
                      <strong>{r.title}</strong>
                    </td>
                    <td>{r.language}</td>
                    <td>{new Date(r.created_at).toLocaleString()}</td>
                    <td>{r.findings.length}</td>
                    <td>
                      <div className="row">
                        <button
                          className="button secondary small"
                          onClick={() => setParams({ id: r.id })}
                        >
                          View Review
                        </button>
                        <button
                          className="icon-button"
                          aria-label={`Export ${r.title}`}
                          onClick={() => downloadReview(r)}
                        >
                          <Download size={17} />
                        </button>
                        <button
                          className="icon-button danger"
                          aria-label={`Delete ${r.title}`}
                          onClick={() => remove(r)}
                        >
                          <Trash2 size={17} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty">
            <History size={30} />
            <h3>No reviews found</h3>
            <p>Try another filter or start a new code review.</p>
            <Link className="button secondary" to="/review">
              Start New Review
            </Link>
          </div>
        )}
      </div>
      {(page > 0 || reviews.length > PAGE_SIZE) && (
        <div className="actions">
          <button
            className="button secondary small"
            disabled={busy || page === 0}
            onClick={() => setPage(page - 1)}
          >
            Previous
          </button>
          <span className="muted">Page {page + 1}</span>
          <button
            className="button secondary small"
            disabled={busy || reviews.length <= PAGE_SIZE}
            onClick={() => setPage(page + 1)}
          >
            Next
          </button>
        </div>
      )}
      {selected && (
        <>
          <button
            className="button secondary close-review"
            onClick={() => setParams({})}
          >
            <X size={16} />
            Close Review
          </button>
          <ReviewResults key={selected.id} review={selected} />
        </>
      )}
    </>
  );
}
