import { ArrowLeft, ArrowRight, Dumbbell, Plus, Search } from 'lucide-react';
import { useCallback, useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api, errorText, type Page, type Trainer } from './api';
import { Busy, Empty, Heading, Notice, Pagination, useRequest } from './components';
import { AvatarEditor } from './people';
import { useSession } from './session';

function TrainerForm({ current, onSave, onClose }: { current?: Trainer; onSave: (trainer: Trainer) => void; onClose: () => void }) {
  const { session } = useSession();
  const token = session!.access_token;
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const active = values.get('active') === 'on';
    if (current?.is_active && !active && !window.confirm('Ngừng hoạt động huấn luyện viên này?')) return;
    setWorking(true);
    setError('');
    try {
      const saved = await api<Trainer>(current ? `/api/trainers/${current.id}` : '/api/trainers', {
        method: current ? 'PATCH' : 'POST', body: JSON.stringify({
          full_name: values.get('full_name'), specialization: values.get('specialization'),
          phone: String(values.get('phone')).trim() || null, bio: String(values.get('bio')).trim() || null, is_active: active,
        }),
      }, token);
      onSave(saved);
    } catch (reason) { setError(errorText(reason)); }
    finally { setWorking(false); }
  }

  return <section className="panel form-panel" aria-labelledby="trainer-form-title"><h2 id="trainer-form-title">{current ? 'Cập nhật huấn luyện viên' : 'Thêm huấn luyện viên'}</h2>
    {error && <Notice message={error} />}
    <form className="form-stack" onSubmit={save}>
      <label>Họ và tên<input name="full_name" defaultValue={current?.full_name} maxLength={120} required /></label>
      <label>Chuyên môn<input name="specialization" defaultValue={current?.specialization} maxLength={150} required /></label>
      <label>Số điện thoại<input type="tel" name="phone" defaultValue={current?.phone ?? ''} maxLength={20} /></label>
      <label>Giới thiệu<textarea name="bio" rows={4} maxLength={2000} defaultValue={current?.bio ?? ''} /></label>
      <label className="check"><input type="checkbox" name="active" defaultChecked={current?.is_active ?? true} /> Đang hoạt động</label>
      <div className="actions"><button className="button primary" disabled={working}>{working ? 'Đang lưu…' : 'Lưu huấn luyện viên'}</button>
        <button className="button secondary" type="button" disabled={working} onClick={onClose}>Đóng</button></div>
    </form>
  </section>;
}

export function TrainersPage() {
  const { session } = useSession();
  const { user, access_token: token } = session!;
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState('');
  const [includeInactive, setIncludeInactive] = useState(false);
  const [adding, setAdding] = useState(false);
  const navigate = useNavigate();
  const load = useCallback(() => api<Page<Trainer>>(`/api/trainers?${new URLSearchParams({ q: query, offset: String(offset), include_inactive: String(includeInactive) })}`, {}, token),
    [includeInactive, offset, query, token]);
  const { data, error, reload } = useRequest(load);

  return <><Heading title="Huấn luyện viên" actions={user.role === 'ADMIN' && <button className="button primary" onClick={() => setAdding(true)}><Plus size={18} aria-hidden="true" /> Thêm huấn luyện viên</button>} />
    {adding && <TrainerForm onClose={() => setAdding(false)} onSave={trainer => navigate(`/trainers/${trainer.id}`)} />}
    <form className="search-form" role="search" onSubmit={event => {
      event.preventDefault();
      setQuery(String(new FormData(event.currentTarget).get('q')).trim());
      setOffset(0);
    }}>
      <Search size={19} aria-hidden="true" /><input type="search" name="q" aria-label="Tìm huấn luyện viên" placeholder="Tên, mã hoặc chuyên môn" />
      <button className="button secondary">Tìm</button>
    </form>
    {user.role !== 'MEMBER' && <label className="trainer-filter"><input type="checkbox" checked={includeInactive} onChange={event => { setIncludeInactive(event.target.checked); setOffset(0); }} /> Gồm huấn luyện viên ngừng hoạt động</label>}
    {error && <><Notice message={error} /><button className="button secondary" onClick={reload}>Tải lại</button></>}
    {!data && !error && <Busy />}
    {data && (data.items.length ? <div className="card-grid">{data.items.map(trainer => <article key={trainer.id} className="panel trainer-card">
      <span className="item-icon"><Dumbbell size={20} aria-hidden="true" /></span>
      <div><h2>{trainer.full_name}</h2><p className="muted">{trainer.specialization}</p></div>
      {!trainer.is_active && <span className="status neutral">Ngừng hoạt động</span>}
      <Link className="text-link commerce-table-link" to={`/trainers/${trainer.id}`}>Xem hồ sơ <ArrowRight size={16} aria-hidden="true" /></Link>
    </article>)}</div> : <Empty>Không tìm thấy huấn luyện viên.</Empty>)}
    {data && <Pagination {...data} onChange={setOffset} />}
  </>;
}

export function TrainerDetailPage() {
  const { id } = useParams();
  const { session } = useSession();
  const { user, access_token: token } = session!;
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState('');
  const endpoint = `/api/trainers/${id}`;
  const load = useCallback(() => api<Trainer>(endpoint, {}, token), [endpoint, token]);
  const { data, error, reload } = useRequest(load);
  const admin = user.role === 'ADMIN';
  return <><Link className="back-link" to="/trainers"><ArrowLeft size={17} aria-hidden="true" /> Huấn luyện viên</Link>
    <Heading title={data?.full_name ?? 'Hồ sơ huấn luyện viên'} subtitle={data?.trainer_code} actions={data && admin && <button className="button secondary" onClick={() => { setEditing(true); setNotice(''); }}>Chỉnh sửa</button>} />
    {notice && <Notice message={notice} good />}
    {error && <Notice message={error} />}
    {!data && !error && <Busy />}
    {editing && data && <TrainerForm key={data.id} current={data} onClose={() => setEditing(false)} onSave={() => { setEditing(false); setNotice('Đã cập nhật huấn luyện viên.'); reload(); }} />}
    {data && <div className="profile-grid profile-workspace">
      <section className="panel profile-panel operations-card"><h2>Hồ sơ chuyên môn</h2>
        <dl className="details"><div><dt>Chuyên môn</dt><dd>{data.specialization}</dd></div>
          {data.phone && <div><dt>Số điện thoại</dt><dd>{data.phone}</dd></div>}
          <div><dt>Trạng thái</dt><dd>{data.is_active ? 'Đang hoạt động' : 'Ngừng hoạt động'}</dd></div></dl>
        {data.bio && <p className="muted">{data.bio}</p>}
      </section>
      <AvatarEditor avatarUrl={data.avatar_url} endpoint={`${endpoint}/avatar`} onChange={admin ? reload : undefined} />
    </div>}
  </>;
}
