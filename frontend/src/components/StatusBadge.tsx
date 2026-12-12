import React from "react";
import { AlertTriangle, CheckCircle2, Clock, FileCheck2, HelpCircle, Lock, MinusCircle, XCircle } from "lucide-react";

type Variant = "green" | "amber" | "orange" | "red" | "blue" | "slate" | "teal";

const STATUS_STYLE: Record<
  string,
  { variant: Variant; icon: "check" | "clock" | "warn" | "uncertain" | "blank" | "error" | "lock" | "file" }
> = {
  FINALIZED: { variant: "green", icon: "check" },
  PUBLISHED: { variant: "green", icon: "lock" },
  APPROVED: { variant: "green", icon: "check" },
  ACTIVE: { variant: "green", icon: "check" },
  AUTO_ACCEPTED: { variant: "green", icon: "check" },
  CONFIRMED: { variant: "green", icon: "check" },
  CORRECT: { variant: "green", icon: "check" },
  VERIFIED: { variant: "green", icon: "check" },
  RESOLVED: { variant: "green", icon: "check" },
  ALLOW: { variant: "green", icon: "check" },
  COMPLETED: { variant: "green", icon: "check" },
  HIGH: { variant: "green", icon: "check" },

  CORRECTED: { variant: "blue", icon: "file" },
  PARSED: { variant: "blue", icon: "file" },
  DRAFT: { variant: "blue", icon: "file" },
  PROCESSING: { variant: "teal", icon: "clock" },
  READY_FOR_SCORING: { variant: "blue", icon: "file" },

  MANUAL_REVIEW: { variant: "amber", icon: "warn" },
  MULTIPLE_MARKS: { variant: "amber", icon: "warn" },
  PENDING_REVIEW: { variant: "amber", icon: "warn" },
  PENDING: { variant: "amber", icon: "clock" },
  PENDING_ACTIVATION: { variant: "amber", icon: "clock" },
  IDENTITY_CONFIRMATION_REQUIRED: { variant: "amber", icon: "warn" },
  COMPLETED_WITH_ERRORS: { variant: "amber", icon: "warn" },
  UNVERIFIED: { variant: "amber", icon: "clock" },
  MEDIUM: { variant: "amber", icon: "warn" },
  STEP_UP: { variant: "amber", icon: "warn" },
  QUEUED: { variant: "amber", icon: "clock" },

  NEEDS_REVIEW: { variant: "orange", icon: "uncertain" },
  UNCERTAIN: { variant: "orange", icon: "uncertain" },

  BLANK: { variant: "slate", icon: "blank" },
  UNANSWERED: { variant: "slate", icon: "blank" },

  FAILED: { variant: "red", icon: "error" },
  INVALID_QUESTION: { variant: "red", icon: "error" },
  INVALID_REGION: { variant: "red", icon: "error" },
  INCORRECT: { variant: "red", icon: "error" },
  BLOCKED: { variant: "red", icon: "error" },
  REVOKED: { variant: "red", icon: "error" },
  DISABLED: { variant: "red", icon: "error" },
  CRITICAL: { variant: "red", icon: "error" },
  LOW: { variant: "red", icon: "error" },
  DENY: { variant: "red", icon: "error" },
};

export const StatusBadge: React.FC<{
  status: string;
  label?: string;
  variantOverride?: Variant;
  className?: string;
}> = ({ status, label, variantOverride, className = "" }) => {
  const key = (status || "").toUpperCase();
  const cfg = STATUS_STYLE[key] || { variant: "slate" as Variant, icon: "file" as const };
  const variant = variantOverride || cfg.variant;
  const text = label ?? status;

  const renderIcon = () => {
    switch (cfg.icon) {
      case "check":
        return <CheckCircle2 size={12} aria-hidden="true" />;
      case "clock":
        return <Clock size={12} aria-hidden="true" />;
      case "warn":
        return <AlertTriangle size={12} aria-hidden="true" />;
      case "uncertain":
        return <HelpCircle size={12} aria-hidden="true" />;
      case "blank":
        return <MinusCircle size={12} aria-hidden="true" />;
      case "error":
        return <XCircle size={12} aria-hidden="true" />;
      case "lock":
        return <Lock size={12} aria-hidden="true" />;
      default:
        return <FileCheck2 size={12} aria-hidden="true" />;
    }
  };

  return (
    <span className={`badge badge-${variant} ${className}`.trim()}>
      {renderIcon()}
      <span>{text}</span>
    </span>
  );
};
