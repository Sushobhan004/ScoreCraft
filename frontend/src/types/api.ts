export type RoleName = "SUPER_ADMIN" | "REVIEWER" | "USER";

export interface UserInfo {
  id: string;
  username: string;
  email: string;
  account_status: string;
  totp_enabled: boolean;
  roles: RoleName[];
  created_at: string;
  last_login_at: string | null;
}

export interface TrustedDevice {
  id: string;
  user_id: string;
  username: string;
  device_label: string;
  credential_id: string;
  device_status: "PENDING" | "APPROVED" | "BLOCKED" | "REVOKED";
  approved_at: string | null;
  created_at: string;
  last_used_at: string | null;
}

export interface ExamSet {
  id: string;
  set_code: string;
  total_questions: number;
  question_order_mapping: Record<string, number>;
}

export interface MarkingScheme {
  id: string;
  scheme_name: string;
  correct_marks: string;
  incorrect_marks: string;
  unanswered_marks: string;
  multiple_selection_policy: string;
  rounding_policy: string;
  version: number;
}

export interface Exam {
  id: string;
  name: string;
  description: string;
  exam_date: string;
  organization: string;
  subject: string;
  duration_minutes: number | null;
  total_questions: number;
  status: string;
  sets: ExamSet[];
  active_marking_scheme: MarkingScheme | null;
}

export interface AnswerKeyQuestion {
  question_number: number;
  accepted_answer_sets: string[][];
  section_id: string;
  is_dropped: boolean;
  dropped_policy: string;
  is_bonus: boolean;
  bonus_marks: string;
  is_verified: boolean;
}

export interface AnswerKeyVersion {
  id: string;
  exam_id: string;
  exam_set_id: string;
  set_code: string;
  version_number: number;
  status: "DRAFT" | "PARSED" | "PUBLISHED" | "SUPERSEDED";
  approved_by: string | null;
  published_at: string | null;
  created_at: string;
  questions: AnswerKeyQuestion[];
}

export interface SheetTemplateOption {
  name: string;
  display_name: string;
  options_per_question: number;
  columns: number;
  mode: string;
}

export interface RecognizedAnswer {
  id: string;
  question_number: number;
  extracted_options: string[];
  extracted_text: string;
  confidence: number;
  calibrated_confidence: number;
  recognition_method: string;
  source_page: number;
  bounding_box: { x: number; y: number; w: number; h: number; page_width: number; page_height: number };
  review_status: "AUTO_ACCEPTED" | "NEEDS_REVIEW" | "CONFIRMED" | "CORRECTED" | "INVALID_QUESTION";
  detection_status?: "A" | "B" | "C" | "D" | "E" | "BLANK" | "MULTIPLE_MARKS" | "UNCERTAIN" | "INVALID_REGION";
  confidence_tier?: "HIGH" | "MEDIUM" | "LOW";
  review_required?: boolean;
  is_blank: boolean;
  anomaly_flags: string[];
  crop_url: string;
  review_history: Array<{
    id: string;
    previous_answer: string[];
    corrected_answer: string[];
    correction_reason: string;
    reviewed_by: string | null;
    reviewed_at: string;
  }>;
}

export interface DocumentPageInfo {
  id: string;
  page_number: number;
  orientation: number;
  skew_angle: number;
  width: number;
  height: number;
  processing_status: string;
  image_url: string;
}

export interface StudentSubmission {
  id: string;
  student_id: string;
  student_name: string;
  roll_number: string;
  institution: string;
  class_or_semester: string;
  student_email: string;
  exam_id: string;
  exam_name: string;
  exam_date: string;
  exam_set_id: string;
  set_code: string;
  uploaded_document_id: string;
  document_status: string;
  batch_id: string | null;
  submission_status: string;
  identity_confirmed: boolean;
  ocr_extracted_metadata: Record<string, unknown>;
  submitted_at: string;
  error_message: string;
  evaluation_id: string | null;
  evaluation_status: string | null;
  total_marks: string | null;
  maximum_marks: string | null;
}

export interface EvaluationSummary {
  id: string;
  document_id: string;
  student_submission_id: string | null;
  student_name: string;
  roll_number: string | null;
  exam_id: string;
  exam_name: string;
  set_code: string | null;
  answer_key_version_number: number;
  marking_scheme_version: number;
  engine_version: string;
  total_marks: string;
  maximum_marks: string;
  correct_count: number;
  incorrect_count: number;
  unanswered_count: number;
  accuracy_percentage: string;
  serial_number: number | null;
  status: "DRAFT" | "FINALIZED";
  evaluated_at: string;
  finalized_at: string | null;
  revisions: Array<{
    revision_number: number;
    previous_total_marks: string;
    new_total_marks: string;
    correction_reason: string;
    corrected_by: string | null;
    corrected_at: string;
  }>;
}

export interface EvaluationItem {
  id: string;
  question_number: number;
  submitted_options: string[];
  accepted_answer_sets: string[][];
  result_status: string;
  awarded_marks: string;
  maximum_marks: string;
  review_status: string;
}

export interface RegisterRow {
  serial_number: number;
  evaluation_id: string;
  submission_id: string | null;
  student_id: string | null;
  student_name: string;
  roll_number: string;
  institution: string;
  examination: string;
  exam_date: string;
  paper_set: string;
  total_questions: number;
  correct_answers: number;
  incorrect_answers: number;
  unattempted: number;
  total_marks: string;
  maximum_marks: string;
  accuracy: string;
  evaluation_status: string;
  evaluated_at: string;
  revision_count: number;
}
