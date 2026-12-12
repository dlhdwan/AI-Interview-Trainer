import { Link } from "react-router-dom";
import { failureMessageVi } from "../../api/errors";
import { MessageScreen } from "../ui/MessageScreen";
import { buttonClass } from "../ui/buttonClass";

interface FailedViewProps {
  failureCode: string | null;
}

export function FailedView({ failureCode }: FailedViewProps) {
  return (
    <MessageScreen
      alert
      title="Buổi phỏng vấn bị dừng giữa chừng"
      actions={
        <Link to="/new" className={buttonClass("primary")}>
          Tạo buổi mới
        </Link>
      }
    >
      {failureMessageVi(failureCode)}
    </MessageScreen>
  );
}
