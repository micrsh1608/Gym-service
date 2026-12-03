import { Building2, Plus, Search, Users } from 'lucide-react';
import { useCallback, useState, type FormEvent } from 'react';
import { api, errorText, type Page, type TrainingRoom } from './api';
import { Busy, Empty, Heading, Notice, Pagination, useRequest } from './components';
import { useSession } from './session';

function RoomForm({
  current,
  onSave,
  onClose,
}: {
  current?: TrainingRoom;
  onSave: () => void;
  onClose: () => void;
}) {
  const { session } = useSession();
  const token = session!.access_token;
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const active = fields.get('active') === 'on';
    if (current?.is_active && !active && !window.confirm(`Ngừng hoạt động phòng ${current.name}?`)) return;
    setWorking(true);
    setError('');
    try {
      await api<TrainingRoom>(current ? `/api/rooms/${current.id}` : '/api/rooms', {
        method: current ? 'PATCH' : 'POST',
        body: JSON.stringify({
          name: fields.get('name'),
          capacity: Number(fields.get('capacity')),
          description: String(fields.get('description')).trim() || null,
          is_active: active,
        }),
      }, token);
      onSave();
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setWorking(false);
    }
  }

  return <section className="panel form-panel" aria-labelledby="room-form-title">
    <h2 id="room-form-title">{current ? 'Cập nhật phòng tập' : 'Thêm phòng tập'}</h2>
    {error && <Notice message={error} />}
    <form key={current?.id ?? 'new'} className="form-stack" onSubmit={save}>
      <div className="form-columns">
        <label>Tên phòng<input name="name" defaultValue={current?.name} maxLength={120} required /></label>
        <label>Sức chứa tối đa<input name="capacity" type="number" min="1" max="10000" defaultValue={current?.capacity ?? 20} required /></label>
      </div>
      <label>Mô tả<textarea name="description" rows={3} maxLength={2000} defaultValue={current?.description ?? ''} /></label>
      <label className="check"><input type="checkbox" name="active" defaultChecked={current?.is_active ?? true} /> Đang hoạt động</label>
      <div className="actions">
        <button className="button primary" disabled={working}>{working ? 'Đang lưu…' : 'Lưu phòng'}</button>
        <button className="button secondary" type="button" disabled={working} onClick={onClose}>Đóng</button>
      </div>
    </form>
  </section>;
}

export function RoomsPage() {
  const { session } = useSession();
  const { user, access_token: token } = session!;
  const admin = user.role === 'ADMIN';
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState('');
  const [includeInactive, setIncludeInactive] = useState(false);
  const [editing, setEditing] = useState<TrainingRoom | 'new' | null>(null);
  const [notice, setNotice] = useState('');

  const load = useCallback(() => api<Page<TrainingRoom>>(
    `/api/rooms?${new URLSearchParams({ q: query, offset: String(offset), include_inactive: String(includeInactive) })}`,
    {},
    token,
  ), [includeInactive, offset, query, token]);
  const { data, error, reload } = useRequest(load);

  return <>
    <Heading
      title="Phòng tập"
      subtitle="Quản lý sức chứa và không gian tổ chức lớp nhóm, tránh trùng lịch phòng."
      actions={admin && <button className="button primary" onClick={() => { setEditing('new'); setNotice(''); }}><Plus size={18} aria-hidden="true" /> Thêm phòng</button>}
    />
    {notice && <Notice message={notice} good />}
    {editing && <RoomForm
      current={editing === 'new' ? undefined : editing}
      onClose={() => setEditing(null)}
      onSave={() => {
        setNotice(editing === 'new' ? 'Đã thêm phòng tập mới.' : 'Đã cập nhật thông tin phòng tập.');
        setEditing(null);
        reload();
      }}
    />}
    <form className="search-form" role="search" onSubmit={event => {
      event.preventDefault();
      setQuery(String(new FormData(event.currentTarget).get('q')).trim());
      setOffset(0);
    }}>
      <Search size={19} aria-hidden="true" />
      <input type="search" name="q" aria-label="Tìm phòng tập" placeholder="Tên hoặc mô tả phòng tập" />
      <button className="button secondary">Tìm</button>
    </form>
    {user.role !== 'MEMBER' && <label className="trainer-filter">
      <input type="checkbox" checked={includeInactive} onChange={event => { setIncludeInactive(event.target.checked); setOffset(0); }} />
      {' '}Gồm phòng ngừng hoạt động
    </label>}
    {error && <><Notice message={error} /><button className="button secondary" onClick={reload}>Tải lại</button></>}
    {!data && !error && <Busy />}
    {data && (data.items.length ? <div className="card-grid">{data.items.map(room => <article key={room.id} className="panel trainer-card">
      <span className="item-icon"><Building2 size={20} aria-hidden="true" /></span>
      <div>
        <h2>{room.name}</h2>
        <p className="muted"><Users size={15} aria-hidden="true" /> Tối đa {room.capacity} học viên</p>
        {room.description && <p className="muted">{room.description}</p>}
      </div>
      {!room.is_active && <span className="status neutral">Ngừng hoạt động</span>}
      {admin && <button className="button secondary small" onClick={() => { setEditing(room); setNotice(''); }}>Chỉnh sửa</button>}
    </article>)}</div> : <Empty>Chưa có phòng tập phù hợp.</Empty>)}
    {data && <Pagination {...data} onChange={setOffset} />}
  </>;
}
