export type Role = 'MEMBER' | 'STAFF' | 'ADMIN';

export interface User {
  id: string;
  email: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  avatar_url: string | null;
}

export interface Session { access_token: string; user: User }
export interface Page<T> { items: T[]; total: number; limit: number; offset: number }
export interface Plan { id: string; name: string; amount_vnd: number; duration_days: number; is_active: boolean }
export interface Purchase {
  id: string;
  plan_id: string;
  plan_name: string;
  amount_vnd: number;
  duration_days: number;
  status: 'PENDING_PAYMENT' | 'SCHEDULED' | 'ACTIVE' | 'EXPIRED';
  payment_order_id: string | null;
  starts_at: string | null;
  ends_at: string | null;
}
export interface Payment {
  id: string;
  subscription_id: string;
  amount_vnd: number;
  provider: 'MOCK' | 'VNPAY';
  status: 'PENDING' | 'PAID' | 'FAILED';
  created_at: string;
}
export interface GymClass {
  id: string;
  name: string;
  instructor: string;
  starts_at: string;
  ends_at: string;
  capacity: number;
  booked_count: number;
  status: 'SCHEDULED' | 'CANCELLED';
}
export interface Booking { id: string; class_id: string; status: 'BOOKED' | 'CANCELLED' }
export interface MyBooking extends Booking {
  gym_class: Pick<GymClass, 'name' | 'instructor' | 'starts_at' | 'ends_at' | 'status'>;
}
export interface Attendance { id: string; member_id: string; checked_in_at: string; local_date: string }

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code: string | undefined) {
    super(message);
  }
}

const errors: Record<string, string> = {
  ALREADY_BOOKED: 'Bạn đã đặt lớp này.',
  ALREADY_CHECKED_IN: 'Hội viên đã check-in hôm nay.',
  CLASS_FULL: 'Lớp đã hết chỗ.',
  CLASS_UNAVAILABLE: 'Lịch lớp đã thay đổi. Vui lòng tải lại và thử lại.',
  EMAIL_TAKEN: 'Email này đã được sử dụng.',
  INVALID_CREDENTIALS: 'Email hoặc mật khẩu không đúng.',
  INVALID_TOKEN: 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.',
  MEMBERSHIP_REQUIRED: 'Hội viên cần có gói tập còn hiệu lực tại thời điểm này.',
  MEMBERSHIP_UNAVAILABLE: 'Chưa thể xác minh gói tập. Vui lòng thử lại.',
  PAYMENT_UNAVAILABLE: 'Dịch vụ thanh toán đang bận. Bấm lại để tiếp tục đơn này.',
  PAYMENT_REVIEW_REQUIRED: 'Đơn đang chờ đối soát. Vui lòng kiểm tra lại sau.',
  VALIDATION_ERROR: 'Vui lòng kiểm tra lại dữ liệu đã nhập.',
  AVATAR_TOO_LARGE: 'Ảnh vượt quá giới hạn 5 MiB.',
  INVALID_AVATAR_TYPE: 'Hãy chọn ảnh JPEG, PNG hoặc WebP hợp lệ.',
  STORAGE_UNAVAILABLE: 'Kho ảnh chưa sẵn sàng. Vui lòng thử lại sau.',
};

async function request(path: string, options: RequestInit, token?: string): Promise<Response> {
  const headers = new Headers(options.headers);
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (token) headers.set('Authorization', `Bearer ${token}`);
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const code = body?.error?.code;
    const invalidEmail = code === 'VALIDATION_ERROR' && body.error.details?.some(
      (detail: { field?: string }) => detail.field === 'body.email',
    );
    const message = invalidEmail ? 'Vui lòng nhập địa chỉ email hợp lệ.'
      : errors[code] ?? body?.error?.message ?? `Yêu cầu thất bại (${response.status}).`;
    if (response.status === 401 && token) window.dispatchEvent(new Event('gymflow:expired'));
    throw new ApiError(message, response.status, code);
  }
  return response;
}

export async function api<T>(path: string, options: RequestInit = {}, token?: string): Promise<T> {
  const response = await request(path, options, token);
  return response.status === 204 ? undefined as T : response.json();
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
