import { Eye, EyeOff, Search, UserRound } from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { api, apiBlob, errorText, type Page, type Session, type User } from './api';
import { Brand, Busy, Empty, Heading, Notice, Pagination, Status, useRequest } from './components';
import { useSession } from './session';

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

  return <div className="auth-layout">
    <main className="auth-main"><Brand /><div className="auth-form-wrap" key={String(register)}>
      <h1>{register ? 'Tạo tài khoản' : 'Chào mừng trở lại'}</h1>
      <p className="muted">{register ? 'Đăng ký hội viên để mua gói và đặt lịch tập.' : 'Đăng nhập để quản lý lịch tập và gói hội viên.'}</p>
      {error && <Notice message={error} />}
      <form className="form-stack" onSubmit={submit}>
        {register && <label>Họ và tên<input name="display_name" autoComplete="name" placeholder="Nguyễn Minh Anh" maxLength={120} required /></label>}
        <label>Email<input name="email" type="email" autoComplete="email" placeholder="ban@example.com" required /></label>
        <label>Mật khẩu<span className="password"><input name="password" type={visible ? 'text' : 'password'} autoComplete={register ? 'new-password' : 'current-password'} minLength={register ? 8 : undefined} placeholder={register ? 'Tối thiểu 8 ký tự' : 'Nhập mật khẩu'} required /><button aria-label={visible ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'} type="button" onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={20} /> : <Eye size={20} />}</button></span></label>
        <button className="button primary" disabled={submitting}>{submitting ? 'Đang xử lý…' : register ? 'Tạo tài khoản' : 'Đăng nhập'}</button>
      </form>
      <p className="auth-switch">{register ? 'Đã có tài khoản?' : 'Chưa có tài khoản?'} <Link to={register ? '/login' : '/register'} onClick={() => { setError(''); setVisible(false); }}>{register ? 'Đăng nhập' : 'Đăng ký hội viên'}</Link></p>
    </div></main>
    <div className="auth-visual" aria-hidden="true" />
  </div>;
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

  return <><Heading title="Hồ sơ" subtitle="Thông tin tài khoản GymFlow của bạn." /><div className="profile-grid"><section className="panel"><form className="form-stack" onSubmit={submit}>
    {status.message && <Notice {...status} />}<label>Họ và tên<input name="display_name" defaultValue={user.display_name} required maxLength={120} /></label>
    <label>Email<input value={user.email} readOnly /></label><button className="button primary" disabled={busy}>Lưu thay đổi</button>
  </form></section><AvatarEditor /></div></>;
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

  return <section className="panel avatar-panel"><h2>Ảnh đại diện</h2>
    <div className="profile-avatar">{image ? <img src={image} alt="Ảnh đại diện của bạn" /> : <UserRound size={32} aria-hidden="true" />}</div>
    {status.message && <Notice {...status} />}
    <form className="form-stack" onSubmit={upload}>
      <label>Chọn ảnh<input type="file" name="file" accept="image/jpeg,image/png,image/webp" required disabled={busy} /></label>
      <span className="muted">JPEG, PNG hoặc WebP, tối đa 5 MiB.</span>
      <div className="actions"><button className="button primary" disabled={busy}>Tải ảnh lên</button>
        {user.avatar_url && <button type="button" className="button secondary" disabled={busy} onClick={remove}>Xóa ảnh</button>}
      </div>
    </form>
  </section>;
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
    <form className="search-form" onSubmit={(event) => { event.preventDefault(); setOffset(0); setQuery(String(new FormData(event.currentTarget).get('search')).trim()); }}>
      <Search size={20} /><input aria-label="Tên hoặc email hội viên" name="search" placeholder="Tên hoặc email hội viên" /><button className="button secondary">Tìm kiếm</button>
    </form>
    {editing && <section className="panel form-panel"><h2>Cập nhật hội viên</h2><form key={editing.id} className="form-stack" onSubmit={save}>
      {notice && <Notice message={notice} />}<label>Họ và tên<input name="display_name" defaultValue={editing.display_name} required maxLength={120} /></label>
      <label className="check"><input type="checkbox" name="is_active" defaultChecked={editing.is_active} /> Tài khoản đang hoạt động</label>
      <div className="actions"><button className="button primary" disabled={saving}>Lưu</button><button type="button" className="button secondary" onClick={() => setEditing(null)}>Đóng</button></div>
    </form></section>}
    {error && <Notice message={error} />}{!data && !error && <Busy />}
    {data && <section className="panel table-panel">{data.items.length ? <table><thead><tr><th>Họ và tên</th><th>Email</th><th>Trạng thái</th>{admin && <th>Thao tác</th>}</tr></thead>
      <tbody>{data.items.map(user => <tr key={user.id}><td><strong>{user.display_name}</strong></td><td>{user.email}</td><td>{user.is_active ? <Status status="ACTIVE" /> : <span className="muted">Đã khóa</span>}</td>
        {admin && <td><button className="button secondary small" onClick={() => { setNotice(''); setEditing(user); }}>Chỉnh sửa</button></td>}</tr>)}</tbody></table> : <Empty>Không tìm thấy hội viên.</Empty>}</section>}
    {data && <Pagination offset={offset} total={data.total} limit={data.limit} onChange={setOffset} />}
  </>;
}
