import { AlertCircle } from "lucide-react";
import { displayMessage } from "../../services/api";
export default function ErrorMessage({ message }) {
  return message ? (
    <div role="alert" className="error">
      <AlertCircle size={19} />
      <span>{displayMessage(message)}</span>
    </div>
  ) : null;
}
