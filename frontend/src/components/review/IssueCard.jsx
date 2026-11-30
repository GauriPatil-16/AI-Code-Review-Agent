import { Bug, ShieldAlert, Lightbulb } from "lucide-react";
import MarkdownContent from "../common/MarkdownContent";
export default function IssueCard({ issue, language }) {
  const Icon =
    issue.category === "security"
      ? ShieldAlert
      : issue.category === "bug"
        ? Bug
        : Lightbulb;
  return (
    <article className="issue-card">
      <div className="issue-heading">
        <Icon size={19} />
        <h3><MarkdownContent inline>{issue.title}</MarkdownContent></h3>
      </div>
      <div className="issue-meta">
        {issue.file && issue.file !== "snippet" ? issue.file : "Submitted code"}
        {issue.line ? " · Line " + issue.line : ""}
      </div>
      <div className="issue-severity">
        <span>Severity</span>
        <span className={"badge " + issue.severity}>{issue.severity}</span>
      </div>
      <h4 className="issue-label">Explanation</h4>
      <MarkdownContent language={language}>{issue.description}</MarkdownContent>
      <div className="suggestion">
        <strong>Suggested Fix</strong>
        <MarkdownContent language={language}>
          {issue.suggestion.replace(
            /and rerun Ruff\.?/i,
            "and review the code again.",
          )}
        </MarkdownContent>
      </div>
    </article>
  );
}
