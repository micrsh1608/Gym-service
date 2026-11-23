import { ArrowRight, Eye, EyeOff, ImagePlus, LockKeyhole, Mail, Search, UserRound } from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { api, apiBlob, errorText, type Page, type Session, type User } from './api';
import { Brand, Busy, Empty, Heading, Notice, Pagination, useRequest } from './components';
import { useSession } from './session';
import './people.css';

export function AuthPage({ register = false }: { register?: boolean }) {
  const { session, setSession } = useSession();
  const [visible, setVisible] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const navigate = useNavigate();
  const location = useLocation();
  const target = location.state?.from ?? '/';
  if (session) return <Navigate to={target} replace />;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const credentials = { email: fields.get('email'), password: fields.get('password') };
    setSubmitting(true);
    setError('');
    try {
      if (register) await api('/api/auth/register', {
        method: 'POST', body: JSON.stringify({ ...credentials, display_name: fields.get('display_name') }),
      });
      setSession(await api<Session>('/api/auth/login', { method: 'POST', body: JSON.stringify(credentials) }));
      navigate(target, { replace: true });
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="auth-layout club-auth">
      <main className="auth-main">
        <header className="auth-brand"><Brand /></header>
        <section className="auth-form-wrap" key={String(register)} aria-labelledby="auth-title">
          <h1 id="auth-title">{register ? 'Tạo tài khoản' : 'Chào mừng trở lại'}</h1>
          <p className="muted">{register ? 'Tạo tài khoản hội viên để chọn gói tập và đặt lớp.' : 'Xem lịch lớp, gói tập và lịch sử tập luyện của bạn.'}</p>
          {error && <Notice message={error} />}
          <form className="form-stack" onSubmit={submit}>
            {register && (
              <label htmlFor="auth-name">Họ và tên
                <span className="auth-field">
                  <UserRound size={18} aria-hidden="true" />
                  <input id="auth-name" name="display_name" autoComplete="name" placeholder="Nguyễn Minh Anh" maxLength={120} required />
                </span>
              </label>
            )}
            <label htmlFor="auth-email">Email
              <span className="auth-field">
                <Mail size={18} aria-hidden="true" />
                <input id="auth-email" name="email" type="email" autoComplete="email" placeholder="ban@example.com" required />
              </span>
            </label>
            <div className="auth-password-field">
              <label htmlFor="auth-password">Mật khẩu</label>
              <span className="auth-field password">
                <LockKeyhole size={18} aria-hidden="true" />
                <input id="auth-password" name="password" type={visible ? 'text' : 'password'} autoComplete={register ? 'new-password' : 'current-password'} minLength={register ? 8 : undefined} placeholder={register ? 'Tạo mật khẩu' : 'Nhập mật khẩu'} aria-describedby={register ? 'auth-password-hint' : undefined} required />
                <button aria-label={visible ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'} type="button" onClick={() => setVisible(!visible)}>
                  {visible ? <EyeOff size={19} aria-hidden="true" /> : <Eye size={19} aria-hidden="true" />}
                </button>
              </span>
              {register && <small id="auth-password-hint" className="muted">Tối thiểu 8 ký tự.</small>}
            </div>
            <button className="button primary auth-submit" disabled={submitting}>
              {submitting ? 'Đang xử lý…' : register ? 'Tạo tài khoản' : 'Đăng nhập'}
              {!submitting && <ArrowRight size={19} aria-hidden="true" />}
            </button>
          </form>
          <p className="auth-switch">
            {register ? 'Đã có tài khoản?' : 'Chưa có tài khoản?'}{' '}
            <Link to={register ? '/login' : '/register'} state={location.state} onClick={() => { setError(''); setVisible(false); }}>
              {register ? 'Đăng nhập' : 'Đăng ký hội viên'}
            </Link>
          </p>
        </section>
      </main>
      <div className="auth-visual" aria-hidden="true" />
    </div>
  );
}

export function ProfilePage() {
  const { session, updateUser } = useSession();
  const user = session!.user;
  const [status, setStatus] = useState({ message: '', good: false });
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const display_name = new FormData(event.currentTarget).get('display_name');
    setBusy(true);
    try {
      const saved = await api<User>('/api/profile/me', { method: 'PATCH', body: JSON.stringify({ display_name }) }, session!.access_token);
      updateUser({ display_name: saved.display_name });
      setStatus({ message: 'Đã lưu thay đổi.', good: true });
    } catch (reason) { setStatus({ message: errorText(reason), good: false }); }
    finally { setBusy(false); }
  }

  return <>
    <Heading title="Hồ sơ" subtitle="Cập nhật tên hiển thị và ảnh đại diện của bạn." />
    <div className="profile-grid profile-workspace">
      <section className="panel profile-panel" aria-labelledby="profile-details">
        <header className="profile-panel-heading">
          <span className="item-icon"><UserRound size={21} aria-hidden="true" /></span>
          <h2 id="profile-details">Thông tin tài khoản</h2>
        </header>
        <form className="form-stack" onSubmit={submit}>
          {status.message && <Notice {...status} />}
          <label>Họ và tên<input name="display_name" autoComplete="name" defaultValue={user.display_name} required maxLength={120} /></label>
          <label>Email<input type="email" value={user.email} readOnly /></label>
          <button className="button primary" disabled={busy}>{busy ? 'Đang lưu…' : 'Lưu thay đổi'}</button>
        </form>
      </section>
      <AvatarEditor />
    </div>
  </>;
}

function AvatarEditor() {
  const { session, updateUser } = useSession();
  const { user, access_token: token } = session!;
  const [image, setImage] = useState<string>();
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState({ message: '', good: false });

  useEffect(() => {
    setImage(undefined);
    if (!user.avatar_url) return;
    const controller = new AbortController();
    let objectUrl: string | undefined;
    apiBlob(user.avatar_url, token, controller.signal).then(blob => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setImage(objectUrl);
    }).catch(reason => {
      if (!controller.signal.aborted) setStatus({ message: errorText(reason), good: false });
    });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [user.avatar_url, token, revision]);

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const body = new FormData(form);
    const file = body.get('file');
    if (!(file instanceof File) || !file.size) return;
    if (file.size > 5 * 1024 * 1024) {
      setStatus({ message: 'Ảnh vượt quá giới hạn 5 MiB.', good: false });
      return;
    }
    setBusy(true);
    try {
      const { avatar_url } = await api<{ avatar_url: string }>('/api/profile/me/avatar', { method: 'PUT', body }, token);
      updateUser({ avatar_url });
      setRevision(value => value + 1);
      form.reset();
      setStatus({ message: 'Đã cập nhật ảnh đại diện.', good: true });
    } catch (reason) { setStatus({ message: errorText(reason), good: false }); }
    finally { setBusy(false); }
  }

  async function remove() {
    setBusy(true);
    try {
      await api('/api/profile/me/avatar', { method: 'DELETE' }, token);
      updateUser({ avatar_url: null });
      setStatus({ message: 'Đã xóa ảnh đại diện.', good: true });
    } catch (reason) { setStatus({ message: errorText(reason), good: false }); }
    finally { setBusy(false); }
  }

  return (
    <section className="panel avatar-panel profile-panel" aria-labelledby="profile-photo">
      <header className="profile-panel-heading">
        <span className="item-icon"><ImagePlus size={21} aria-hidden="true" /></span>
        <h2 id="profile-photo">Ảnh đại diện</h2>
      </header>
      <div className="profile-avatar">
        {image ? <img src={image} alt="Ảnh đại diện của bạn" /> : <UserRound size={34} aria-hidden="true" />}
      </div>
      {status.message && <Notice {...status} />}
      <form className="form-stack" onSubmit={upload}>
        <label>Chọn ảnh<input type="file" name="file" accept="image/jpeg,image/png,image/webp" aria-describedby="avatar-file-hint" required disabled={busy} /></label>
        <span id="avatar-file-hint" className="muted">JPEG, PNG hoặc WebP, tối đa 5 MiB.</span>
        <div className="actions">
          <button className="button primary" disabled={busy}>Tải ảnh lên</button>
          {user.avatar_url && <button type="button" className="button secondary" disabled={busy} onClick={remove}>Xóa ảnh</button>}
        </div>
      </form>
    </section>
  );
}

export function MembersPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const admin = session!.user.role === 'ADMIN';
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<User | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState('');
  const load = useCallback(() => api<Page<User>>(`/api/members?q=${encodeURIComponent(query)}&offset=${offset}`, {}, token), [query, offset, token]);
  const { data, error, reload } = useRequest(load);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing) return;
    const fields = new FormData(event.currentTarget);
    setSaving(true);
    setNotice('');
    try {
      await api(`/api/members/${editing.id}`, { method: 'PATCH', body: JSON.stringify({ display_name: fields.get('display_name'), is_active: fields.get('is_active') === 'on' }) }, token);
      setEditing(null);
      reload();
    } catch (reason) { setNotice(errorText(reason)); }
    finally { setSaving(false); }
  }

  return <><Heading title="Hội viên" subtitle="Tra cứu tài khoản theo tên hoặc email." />
    <div className="members-tools">
      <form className="search-form members-search" role="search" aria-label="Tìm hội viên" onSubmit={(event) => { event.preventDefault(); setOffset(0); setQuery(String(new FormData(event.currentTarget).get('search')).trim()); }}>
        <Search size={20} aria-hidden="true" />
        <input type="search" aria-label="Tên hoặc email hội viên" name="search" placeholder="Tên hoặc email hội viên" maxLength={254} />
        <button className="button secondary">Tìm kiếm</button>
      </form>
      {data && <span className="members-count muted" role="status">{data.total} {query ? 'kết quả' : 'hội viên'}</span>}
    </div>
    {editing && <section className="panel form-panel"><h2>Cập nhật hội viên</h2><form key={editing.id} className="form-stack" onSubmit={save}>
      {notice && <Notice message={notice} />}<label>Họ và tên<input name="display_name" defaultValue={editing.display_name} required maxLength={120} /></label>
      <label className="check"><input type="checkbox" name="is_active" defaultChecked={editing.is_active} /> Tài khoản đang hoạt động</label>
      <div className="actions"><button className="button primary" disabled={saving}>Lưu</button><button type="button" className="button secondary" onClick={() => setEditing(null)}>Đóng</button></div>
    </form></section>}
    {error && <Notice message={error} />}{!data && !error && <Busy />}
    {data && <section className="panel table-panel members-table">{data.items.length ? <table aria-label="Danh sách hội viên">
      <thead><tr><th scope="col">Họ và tên</th><th scope="col">Email</th><th scope="col">Trạng thái</th>{admin && <th scope="col">Thao tác</th>}</tr></thead>
      <tbody>{data.items.map(user => <tr key={user.id}>
        <td data-label="Họ và tên"><div className="member-name"><span aria-hidden="true">{user.display_name.trim().split(/\s+/).slice(-2).map(part => part[0]).join('').toUpperCase()}</span><strong>{user.display_name}</strong></div></td>
        <td data-label="Email">{user.email}</td>
        <td data-label="Trạng thái">{user.is_active ? <span className="status success"><span />Đang hoạt động</span> : <span className="status neutral"><span />Đã khóa</span>}</td>
        {admin && <td data-label="Thao tác"><button className="button secondary small" onClick={() => { setNotice(''); setEditing(user); }}>Chỉnh sửa</button></td>}
      </tr>)}</tbody>
    </table> : <Empty>Không tìm thấy hội viên.</Empty>}</section>}
    {data && <Pagination offset={offset} total={data.total} limit={data.limit} onChange={setOffset} />}
  </>;
}
