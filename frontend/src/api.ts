export type Role = 'MEMBER' | 'STAFF' | 'ADMIN';

export interface User {
  id: string;
  email: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  avatar_url: string | null;
  member_code?: string | null;
  phone?: string | null;
  date_of_birth?: string | null;
  must_change_password?: boolean;
  email_verified?: boolean;
  email_verification_required?: boolean;
  email_notifications_enabled?: boolean;
  has_password?: boolean;
  linked_providers?: string[];
}

export interface Session {
  access_token: string;
  user: User;
  expires_in?: number;
  session_id?: string | null;
}

export interface AuthSessionItem {
  id: string;
  user_agent: string | null;
  ip_address: string | null;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  is_current: boolean;
}

export interface GoogleChallenge {
  nonce: string;
  client_id: string;
  expires_in: number;
}

export interface Page<T> { items: T[]; total: number; limit: number; offset: number }
export type PaymentProvider = 'MOCK' | 'VNPAY' | 'CASH' | 'SEPAY';
export interface Plan {
  id: string;
  name: string;
  amount_vnd: number;
  duration_days: number;
  is_active: boolean;
  description?: string | null;
  allows_gym?: boolean;
  allows_group_classes?: boolean;
  booking_advance_days?: number;
  max_future_bookings?: number;
  allows_waitlist?: boolean;
}
export interface Purchase {
  id: string;
  plan_id: string;
  plan_name: string;
  amount_vnd: number;
  duration_days: number;
  status: 'PENDING_PAYMENT' | 'SCHEDULED' | 'ACTIVE' | 'EXPIRED' | 'PAYMENT_FAILED' | 'CANCELLED' | 'REQUIRES_REVIEW' | 'RESOLVED';
  payment_method?: PaymentProvider | 'LEGACY';
  allows_gym_snapshot?: boolean;
  allows_classes_snapshot?: boolean;
  booking_advance_days_snapshot?: number | null;
  max_future_bookings_snapshot?: number | null;
  allows_waitlist_snapshot?: boolean;
  payment_status?: 'PENDING_PAYMENT' | 'PAID' | 'PAYMENT_FAILED' | 'CANCELLED';
  fulfillment_status?: 'PENDING' | 'FULFILLED' | 'REQUIRES_REVIEW' | 'RESOLVED';
  fulfillment_reason?: string | null;
  fulfillment_resolved_at?: string | null;
  fulfillment_resolution_note?: string | null;
  payment_order_id: string | null;
  upgrade_target_subscription_id?: string | null;
  starts_at: string | null;
  ends_at: string | null;
}
export interface FulfillmentReviewItem extends Purchase {
  member_id: string;
  created_at: string;
}
export interface ClassUpgradeStatus {
  eligible: boolean;
  reason: 'ELIGIBLE' | 'ALREADY_HAS_CLASS_ACCESS' | 'NO_ACTIVE_GYM_PLAN';
  amount_vnd: number;
  currency: 'VND';
  booking_advance_days?: number;
  max_future_bookings?: number;
  allows_waitlist?: boolean;
  remaining_days?: number | null;
  target_subscription_id: string | null;
  target_plan_name: string | null;
  target_ends_at: string | null;
  pending_purchase_id: string | null;
  pending_payment_order_id: string | null;
  pending_payment_method: PaymentProvider | 'LEGACY' | null;
}
export interface PurchasePreview {
  plan_id: string;
  plan_name: string;
  amount_vnd: number;
  currency: 'VND';
  duration_days: number;
  allows_gym: boolean;
  allows_group_classes: boolean;
  booking_advance_days?: number;
  max_future_bookings?: number;
  allows_waitlist?: boolean;
  is_renewal: boolean;
  current_active_plan_name: string | null;
  current_active_ends_at: string | null;
  scheduled_count: number;
  estimated_starts_at: string;
  estimated_ends_at: string;
  warnings: string[];
  disclaimer: string;
}
export interface Payment {
  id: string;
  subscription_id: string;
  member_id: string;
  plan_id: string;
  amount_vnd: number;
  currency: 'VND';
  provider: PaymentProvider;
  status: 'PENDING' | 'REVIEW' | 'PAID' | 'FAILED' | 'CANCELLED';
  created_at: string;
  paid_at: string | null;
}
export interface Receipt {
  payment_order_id: string;
  subscription_id: string;
  member_id: string;
  amount_vnd: number;
  currency: 'VND';
  provider: PaymentProvider;
  receipt_no: string | null;
  provider_transaction_no: string | null;
  received_by: string | null;
  paid_at: string;
  status: 'PAID';
  note: string | null;
}
export interface FinanceStats {
  from_at: string;
  to_at: string;
  cash_paid_amount_vnd: number;
  sepay_test_paid_amount_vnd?: number;
  vnpay_sandbox_paid_amount_vnd: number;
  mock_paid_amount_vnd: number;
  paid_count: number;
  pending_count: number;
  review_count: number;
  failed_count: number;
  cancelled_count: number;
  created_orders_count?: number;
  review_backlog_count?: number;
  unresolved_late_success_count?: number;
}
export interface StaffCashSummary {
  from_at: string;
  to_at: string;
  items: Array<{ staff_id: string; receipt_count: number; total_amount_vnd: number }>;
  total_receipt_count: number;
  total_amount_vnd: number;
}
export interface ReconcileResult {
  payment_order_id: string;
  attempt_id: string;
  outcome: 'CONFIRMED_PAID' | 'CONFIRMED_NOT_PAID' | 'STILL_UNKNOWN' | 'CONFLICT' | 'PROVIDER_UNAVAILABLE';
  order_status: Payment['status'];
  attempt_status: string;
  can_retry: boolean;
  evidence: {
    request_id: string;
    txn_ref: string;
    transaction_date: string;
    response_id: string | null;
    response_code: string | null;
    transaction_status: string | null;
    transaction_type: string | null;
    provider_transaction_no: string | null;
    bank_code: string | null;
    pay_date: string | null;
    message: string | null;
    detail: string | null;
  };
}
export interface AuditLog {
  id: string;
  actor_id: string | null;
  actor_role: string;
  action: string;
  resource_type: string;
  resource_id: string;
  reason: string | null;
  before_state: Record<string, unknown> | null;
  after_state: Record<string, unknown> | null;
  correlation_id: string;
  created_at: string;
}
export interface Trainer {
  id: string;
  trainer_code: string;
  full_name: string;
  specialization: string;
  phone?: string | null;
  bio: string | null;
  avatar_url: string | null;
  is_active: boolean;
}
export interface TrainingRoom {
  id: string;
  name: string;
  capacity: number;
  description: string | null;
  is_active: boolean;
}
export type WaitlistState = 'NONE' | 'WAITING' | 'OFFERED' | 'ACCEPTED' | 'EXPIRED' | 'WITHDRAWN' | 'CANCELLED';

export interface GymClass {
  id: string;
  name: string;
  instructor: string;
  starts_at: string;
  ends_at: string;
  capacity: number;
  booked_count: number;
  held_count?: number;
  seats_remaining?: number;
  waitlist_count?: number;
  status: 'SCHEDULED' | 'CANCELLED' | 'COMPLETED';
  trainer_id?: string | null;
  room_id?: string | null;
  room_name?: string | null;
  cancellation_reason?: string | null;
  completed_at?: string | null;
  finalization_status?: 'PENDING' | 'FINALIZED' | 'NEEDS_REVIEW';
  finalized_by_role?: 'STAFF' | 'ADMIN' | 'SYSTEM' | null;
  has_attendance_incident?: boolean;
  incident_note?: string | null;
  review_reason?: string | null;
  schedule_version?: number;
  my_waitlist_state?: WaitlistState | null;
  my_waitlist_position?: number | null;
  my_hold_id?: string | null;
  my_hold_expires_at?: string | null;
}
export interface WaitlistStatus {
  class_id: string;
  state: WaitlistState;
  position: number | null;
  hold_id: string | null;
  expires_at: string | null;
  enqueued_at: string | null;
  waiting_total: number;
}
export interface BookingStrike {
  id: string;
  booking_id: string;
  class_id: string;
  class_name: string;
  class_starts_at: string;
  strike_type: 'LATE_CANCELLATION' | 'NO_SHOW';
  occurred_at: string;
  expires_at: string;
  is_active: boolean;
  is_currently_active: boolean;
  is_consumed?: boolean;
  consumed_by_restriction_id?: string | null;
  reversed_at: string | null;
  reversal_reason: string | null;
}
export interface BookingRestriction {
  id: string;
  starts_at: string;
  ends_at: string;
  status: 'ACTIVE' | 'EXPIRED' | 'REVOKED';
  reason: string;
  trigger_strike_id: string | null;
  revoked_at: string | null;
  reversal_reason: string | null;
  strike_ids: string[];
}
export interface MemberStrikes {
  active_count: number;
  eligible_unconsumed_count?: number;
  restriction_threshold: number;
  restriction_days?: number;
  late_cancellation_hours?: number;
  is_restricted: boolean;
  restricted_until: string | null;
  restriction_reason?: string | null;
  active_restriction?: BookingRestriction | null;
  restriction_history?: BookingRestriction[];
  items: BookingStrike[];
}
export interface MemberBookingQuota {
  allows_group_classes: boolean;
  allows_waitlist: boolean;
  plan_name: string | null;
  subscription_ends_at: string | null;
  booking_advance_days: number | null;
  max_future_bookings: number | null;
  used_future_bookings: number;
  active_hold_count: number;
  remaining_future_bookings: number | null;
  is_restricted: boolean;
  restricted_until: string | null;
  late_cancellation_hours: number;
  restriction_days: number;
}
export interface NotificationItem {
  id: string;
  notification_type: string;
  title: string;
  body: string;
  action_route: string | null;
  expires_at: string | null;
  read_at: string | null;
  created_at: string;
  is_expired: boolean;
}
export interface PolicySection {
  key: string;
  title: string;
  summary: string;
  bullets: string[];
}
export interface PolicyDocument {
  version: string;
  effective_date: string;
  is_demo_notice: boolean;
  demo_disclaimer: string;
  sections: PolicySection[];
}
export interface MemberConsentStatus {
  current_version: string;
  accepted: boolean;
  accepted_at: string | null;
  source: string | null;
  history: Array<{ policy_version: string; source: string; accepted_at: string }>;
}
export interface Booking {
  id: string;
  class_id: string;
  member_id: string;
  status: 'BOOKED' | 'CANCELLED' | 'ATTENDED' | 'NO_SHOW' | 'RELEASED_UNCLAIMED';
  marked_by?: string | null;
  marked_at?: string | null;
  released_at?: string | null;
  release_reason?: string | null;
  cancellation_reason?: string | null;
  attendance_source?: string | null;
  attendance_device_id?: string | null;
}
export interface MyBooking extends Booking {
  gym_class: Pick<GymClass, 'name' | 'instructor' | 'starts_at' | 'ends_at' | 'status' | 'room_name'>;
}
export interface Attendance {
  id: string;
  member_id: string;
  checked_in_at: string;
  local_date: string;
  status?: 'OPEN' | 'CLOSED' | 'LEGACY';
  checked_out_at?: string | null;
  closed_at?: string | null;
  closure_kind?: 'NORMAL' | 'ADMIN_KNOWN_TIME' | 'ADMIN_UNKNOWN_TIME' | null;
  closed_by?: string | null;
  closure_reason?: string | null;
  duration_seconds?: number | null;
  legacy_record?: boolean;
  is_stale?: boolean;
  stale_reason?: 'PREVIOUS_VN_DAY' | 'EXCEEDED_MAX_HOURS' | null;
  check_in_source?: 'STAFF' | 'KIOSK' | 'LEGACY' | null;
  check_out_source?: 'STAFF' | 'KIOSK' | 'SYSTEM' | null;
  check_in_device_id?: string | null;
  check_out_device_id?: string | null;
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code: string | undefined) {
    super(message);
  }
}

const errors: Record<string, string> = {
  ALREADY_BOOKED: 'Bạn đã đặt lớp này.',
  ALREADY_CHECKED_IN: 'Hội viên đang có một lượt tập chưa check-out.',
  CLASS_FULL: 'Lớp đã hết chỗ.',
  CLASS_UNAVAILABLE: 'Lịch lớp đã thay đổi. Vui lòng tải lại và thử lại.',
  EMAIL_TAKEN: 'Email này đã được sử dụng.',
  EMAIL_NOT_VERIFIED: 'Vui lòng xác minh địa chỉ email trước khi đăng nhập.',
  INVALID_ACTION_TOKEN: 'Liên kết không hợp lệ hoặc đã hết hạn.',
  CSRF_ORIGIN_MISMATCH: 'Yêu cầu bị từ chối do nguồn gốc không hợp lệ.',
  GOOGLE_AUTH_UNAVAILABLE: 'Đăng nhập Google hiện chưa được cấu hình.',
  GOOGLE_CHALLENGE_INVALID: 'Phiên xác thực Google đã hết hạn. Vui lòng thử lại.',
  INVALID_GOOGLE_TOKEN: 'Không thể xác minh tài khoản Google.',
  GOOGLE_ACCOUNT_LINK_REQUIRED: 'Email này đã có tài khoản GymFlow. Vui lòng đăng nhập bằng mật khẩu rồi liên kết Google trong Hồ sơ.',
  GOOGLE_EMAIL_MISMATCH: 'Email Google phải trùng với email tài khoản GymFlow hiện tại.',
  GOOGLE_EMAIL_UNVERIFIED: 'Email trên tài khoản Google chưa được xác minh.',
  GOOGLE_IDENTITY_IN_USE: 'Tài khoản Google này đã được liên kết với một tài khoản khác.',
  GOOGLE_ALREADY_LINKED: 'Tài khoản của bạn đã liên kết Google.',
  INVALID_CREDENTIALS: 'Email hoặc mật khẩu không đúng.',
  INVALID_CURRENT_PASSWORD: 'Mật khẩu hiện tại không đúng.',
  INVALID_TOKEN: 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.',
  MEMBER_INACTIVE: 'Tài khoản hội viên đang bị khóa.',
  MEMBERSHIP_REQUIRED: 'Hội viên cần có gói tập còn hiệu lực tại thời điểm này.',
  MEMBERSHIP_UNAVAILABLE: 'Chưa thể xác minh tài khoản/gói tập. Vui lòng thử lại sau khi dịch vụ phục hồi.',
  PLAN_UNAVAILABLE: 'Gói tập đã ngừng bán hoặc chưa đủ quyền lợi mở bán.',
  PAYMENT_UNAVAILABLE: 'Dịch vụ thanh toán đang bận hoặc chưa cấu hình. Bấm lại để tiếp tục đơn này.',
  PAYMENT_REVIEW_REQUIRED: 'Đơn đang chờ đối soát. Vui lòng kiểm tra lại sau hoặc liên hệ quầy.',
  PAYMENT_METHOD_UNAVAILABLE: 'Phương thức thanh toán này hiện chưa khả dụng.',
  PAYMENT_PROVIDER_UNAVAILABLE: 'Phương thức thanh toán này chưa được bật.',
  PAYMENT_AMOUNT_MISMATCH: 'Số tiền đã nhận phải bằng số tiền của đơn.',
  PAYMENT_NOT_CONFIRMABLE: 'Đơn không còn ở trạng thái chờ thu tiền.',
  PAYMENT_NOT_CANCELLABLE: 'Đơn đã chốt nên không thể hủy.',
  PAYMENT_NOT_CHECKOUTABLE: 'Đơn hiện không thể khởi tạo thanh toán trực tuyến.',
  PAYMENT_NOT_RECONCILABLE: 'Đơn này không hỗ trợ đối soát.',
  LEGACY_PAYMENT_UNRESOLVED: 'Chưa tìm thấy đơn thanh toán cũ để liên kết.',
  IDEMPOTENCY_CONFLICT: 'Yêu cầu trước đó có thông tin khác. Hãy kiểm tra lại kết quả đã lưu.',
  MEMBERSHIP_BENEFIT_REQUIRED: 'Gói hiện tại chỉ hỗ trợ tập tại phòng gym. Bạn cần thanh toán thêm 50.000 đ ở mục Gói tập để mở quyền đặt lớp nhóm.',
  ALREADY_HAS_CLASS_ACCESS: 'Gói hiện tại của bạn đã bao gồm quyền đặt lớp nhóm.',
  NO_ACTIVE_GYM_PLAN: 'Bạn cần có gói tập phòng gym đang còn hiệu lực để mua thêm quyền đặt lớp (+50.000 đ).',
  UPGRADE_ALREADY_PENDING: 'Bạn đang có một đơn mở quyền đặt lớp chờ thanh toán. Vui lòng tiếp tục hoặc hủy đơn đó trước.',
  MEMBER_SCHEDULE_CONFLICT: 'Khung giờ này trùng với một lớp bạn đã đặt.',
  TRAINER_SCHEDULE_CONFLICT: 'Huấn luyện viên đã có lớp trong khung giờ này.',
  TRAINER_INACTIVE: 'Huấn luyện viên đã ngừng hoạt động.',
  TRAINER_HAS_FUTURE_CLASSES: 'Hãy chuyển HLV hoặc hủy các lớp đang diễn ra/sắp tới trước.',
  ROOM_NAME_TAKEN: 'Tên phòng tập đã tồn tại.',
  ROOM_INACTIVE: 'Phòng tập đã ngừng hoạt động.',
  ROOM_REQUIRED: 'Vui lòng chọn phòng tập cho lớp.',
  ROOM_SCHEDULE_CONFLICT: 'Phòng tập đã có lớp khác trong khung giờ này.',
  ROOM_CAPACITY_CONFLICT: 'Sức chứa vượt quá giới hạn phòng tập hoặc thấp hơn lớp đã lên lịch.',
  ROOM_HAS_FUTURE_CLASSES: 'Hãy chuyển phòng hoặc hủy các lớp sắp tới trước khi ngừng hoạt động phòng.',
  GYM_SESSION_NOT_OPEN: 'Phiên tập không còn ở trạng thái đang mở.',
  GYM_SESSION_CLOCK_CONFLICT: 'Thời gian check-out không hợp lệ. Vui lòng thử lại.',
  BOOKING_NOT_MARKABLE: 'Không thể điểm danh lượt đặt đã hủy hoặc đã chốt.',
  BOOKING_NOT_CORRECTABLE: 'Chỉ có thể điều chỉnh giữa Có mặt và Vắng cho lượt đặt đã chốt.',
  STRIKE_ALREADY_REVERSED: 'Điểm vi phạm này đã được gỡ trước đó.',
  BOOKING_RESTRICTED: 'Tài khoản đang bị tạm hạn chế đặt lớp 7 ngày do đạt 3 lần vi phạm trong 30 ngày.',
  BOOKING_ADVANCE_LIMIT: 'Lớp nằm ngoài cửa sổ đặt trước của gói hiện tại.',
  FUTURE_BOOKING_LIMIT: 'Bạn đã đạt giới hạn số suất lớp tương lai đồng thời của gói hiện tại.',
  BOOKING_RELEASED_UNCLAIMED: 'Suất đặt trước của bạn đã được giải phóng do chưa điểm danh trước giờ học. Vui lòng liên hệ nhân viên quầy.',
  NO_OPEN_SESSION: 'Không có lượt tập đang mở để check-out.',
  STANDBY_RELEASE_DISABLED: 'Tính năng giải phóng suất standby hiện đang tắt theo chính sách phòng tập.',
  STANDBY_RELEASE_NOT_ALLOWED: 'Chưa đủ điều kiện giải phóng suất standby (chỉ áp dụng trong 5 phút trước giờ học khi không có sự cố).',
  SUBSCRIPTION_NOT_IN_REVIEW: 'Bản ghi gói tập này không còn ở trạng thái chờ xử lý ngoại lệ.',
  POLICY_VERSION_MISMATCH: 'Phiên bản chính sách đã thay đổi. Vui lòng tải lại và xác nhận phiên bản mới nhất.',
  HOLD_EXPIRED: 'Lượt giữ chỗ từ danh sách chờ đã hết hạn.',
  WAITLIST_PRIORITY: 'Chỗ trống đang được ưu tiên cho danh sách chờ.',
  QR_EXPIRED: 'Mã QR đã hết hạn. Vui lòng dùng mã mới trên thẻ hội viên.',
  QR_INVALID: 'Mã QR không hợp lệ.',
  QR_WRONG_PURPOSE: 'Mã QR không đúng mục đích cho Kiosk này.',
  QR_WRONG_CLASS: 'Mã QR này thuộc lớp học khác.',
  QR_ALREADY_USED: 'Mã QR này đã được sử dụng. Vui lòng chờ mã mới.',
  QR_SESSION_REVOKED: 'Phiên đăng nhập phát hành mã QR đã bị thu hồi.',
  SCAN_DEBOUNCED: 'Vừa ghi nhận lượt quét cách đây vài giây. Vui lòng chờ giây lát.',
  CLASS_CHECKIN_WINDOW_CLOSED: 'Ngoài khung giờ điểm danh lớp (mở trước 15 phút đến hết buổi).',
  BOOKING_NOT_FOUND: 'Hội viên chưa đặt chỗ cho lớp học này.',
  KIOSK_AUTH_REQUIRED: 'Thiết bị Kiosk chưa được kích hoạt.',
  KIOSK_DEVICE_REVOKED: 'Phiên thiết bị Kiosk không hợp lệ hoặc đã bị thu hồi.',
  KIOSK_SCOPE_MISMATCH: 'Thiết bị Kiosk không có quyền quét chế độ này.',
  KIOSK_ACTIVATION_INVALID: 'Mã kích hoạt Kiosk không hợp lệ hoặc đã hết hạn.',
  KIOSK_CLASS_NOT_ASSIGNED: 'Thiết bị Kiosk lớp chưa được gán lớp học.',
  VALIDATION_ERROR: 'Vui lòng kiểm tra lại dữ liệu đã nhập.',
  AVATAR_TOO_LARGE: 'Ảnh vượt quá giới hạn 5 MiB.',
  INVALID_AVATAR_TYPE: 'Hãy chọn ảnh JPEG, PNG hoặc WebP hợp lệ.',
  STORAGE_UNAVAILABLE: 'Kho ảnh chưa sẵn sàng. Vui lòng thử lại sau.',
};

type SessionRefresher = () => Promise<Session | null>;
let sessionRefresher: SessionRefresher | null = null;

export function registerSessionRefresher(fn: SessionRefresher | null) {
  sessionRefresher = fn;
}

const NO_AUTO_REFRESH_PATHS = new Set([
  '/api/auth/login',
  '/api/auth/refresh',
  '/api/auth/logout',
  '/api/auth/google',
  '/api/auth/google/challenge',
  '/api/auth/change-password',
]);

async function rawFetch(path: string, options: RequestInit, token?: string): Promise<Response> {
  const method = (options.method ?? 'GET').toUpperCase();
  if (typeof navigator !== 'undefined' && navigator.onLine === false && method !== 'GET' && method !== 'HEAD') {
    throw new ApiError('Thiết bị đang ngoại tuyến. Không thể thực hiện thao tác thay đổi dữ liệu khi mất mạng.', 0, 'OFFLINE');
  }
  const headers = new Headers(options.headers);
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (token) headers.set('Authorization', `Bearer ${token}`);
  return fetch(path, { credentials: 'include', ...options, headers });
}

async function request(path: string, options: RequestInit, token?: string, allowRefresh = true): Promise<Response> {
  let response = await rawFetch(path, options, token);
  if (
    response.status === 401
    && token
    && allowRefresh
    && sessionRefresher
    && !NO_AUTO_REFRESH_PATHS.has(path)
  ) {
    const refreshed = await sessionRefresher();
    if (refreshed?.access_token && refreshed.access_token !== token) {
      response = await rawFetch(path, options, refreshed.access_token);
    }
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const code = body?.error?.code;
    const invalidEmail = code === 'VALIDATION_ERROR' && body.error.details?.some(
      (detail: { field?: string }) => detail.field === 'body.email',
    );
    const serverMessage = typeof body?.error?.message === 'string' ? body.error.message : undefined;
    const preferServer = response.status === 429
      || code === 'VALIDATION_ERROR'
      || code === 'BOOKING_ADVANCE_LIMIT'
      || code === 'FUTURE_BOOKING_LIMIT'
      || code === 'BOOKING_RESTRICTED'
      || code === 'ALREADY_CHECKED_IN'
      || code === 'NO_OPEN_SESSION'
      || code === 'BOOKING_RELEASED_UNCLAIMED'
      || code === 'MEMBERSHIP_UNAVAILABLE';
    const message = invalidEmail ? 'Vui lòng nhập địa chỉ email hợp lệ.'
      : (preferServer && serverMessage) ? serverMessage
        : errors[code] ?? serverMessage ?? `Yêu cầu thất bại (${response.status}).`;
    if (response.status === 401 && token) window.dispatchEvent(new Event('gymflow:expired'));
    throw new ApiError(message, response.status, code);
  }
  return response;
}

export async function api<T>(path: string, options: RequestInit = {}, token?: string): Promise<T> {
  const response = await request(path, options, token);
  return response.status === 204 ? undefined as T : response.json();
}

export async function apiWithStatus<T>(
  path: string,
  options: RequestInit = {},
  token?: string,
): Promise<{ status: number; data: T }> {
  const response = await request(path, options, token);
  const data = response.status === 204 ? (undefined as T) : await response.json();
  return { status: response.status, data };
}

export async function apiBlob(path: string, token: string, signal: AbortSignal): Promise<Blob> {
  const response = await request(path, { signal }, token);
  return response.blob();
}

export const formatMoney = (value: number) => new Intl.NumberFormat('vi-VN', {
  style: 'currency', currency: 'VND',
}).format(value);

const zone = 'Asia/Ho_Chi_Minh';
export const formatTime = (value: string) => new Intl.DateTimeFormat('vi-VN', {
  timeStyle: 'short', timeZone: zone,
}).format(new Date(value));
export const formatDate = (value: string) => new Intl.DateTimeFormat('vi-VN', {
  dateStyle: 'medium', timeZone: zone,
}).format(new Date(value));
export const localDate = (value: string | Date) => new Intl.DateTimeFormat('sv-SE', {
  timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit',
}).format(new Date(value));
export const localDatetime = (value: string) => `${localDate(value)}T${formatTime(value)}`;

export function errorText(error: unknown) {
  return error instanceof Error ? error.message : 'Đã xảy ra lỗi. Vui lòng thử lại.';
}
