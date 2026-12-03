import { ArrowLeft, CheckCircle2, FileText, ShieldAlert } from 'lucide-react';
import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, errorText, formatDate, formatTime, type MemberConsentStatus, type PolicyDocument } from './api';
import { Brand, Busy, Heading, Notice, useRequest } from './components';
import { useSession } from './session';

export function PolicyPage() {
  const { session } = useSession();
  const token = session?.access_token;
  const isMember = session?.user.role === 'MEMBER';
  const [submitting, setSubmitting] = useState(false);
  const [notice, setNotice] = useState({ message: '', good: false });

  const loadPolicy = useCallback(() => api<PolicyDocument>('/api/policies/current'), []);
  const loadConsent = useCallback(
    () => (isMember && token ? api<MemberConsentStatus>('/api/policies/me/consent', {}, token) : Promise.resolve(null)),
    [isMember, token],
  );
  const policyReq = useRequest(loadPolicy);
  const consentReq = useRequest(loadConsent);

  async function acceptPolicy() {
    if (!token || !policyReq.data) return;
    setSubmitting(true);
    setNotice({ message: '', good: false });
    try {
      await api<MemberConsentStatus>(
        '/api/policies/me/consent',
        {
          method: 'POST',
          body: JSON.stringify({ policy_version: policyReq.data.version, source: 'POLICY_PAGE' }),
        },
        token,
      );
      setNotice({ message: `Đã ghi nhận xác nhận Chính sách hội viên phiên bản ${policyReq.data.version}.`, good: true });
      consentReq.reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setSubmitting(false);
    }
  }

  const content = (
    <div className="booking-workspace">
      {!session && (
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
          <Brand />
          <Link className="button secondary small" to="/login"><ArrowLeft size={15} /> Đăng nhập</Link>
        </div>
      )}
      <Heading
        title="Điều khoản & Chính sách hội viên"
        subtitle={policyReq.data ? `Phiên bản ${policyReq.data.version} · Hiệu lực từ ${policyReq.data.effective_date}` : 'Quy định minh bạch về gói tập, đặt lớp, hủy muộn, danh sách chờ và an toàn vào/ra.'}
      />
      {notice.message && <Notice {...notice} />}
      {policyReq.error && <Notice message={policyReq.error} />}
      {!policyReq.data && !policyReq.error && <Busy />}
      {policyReq.data && (
        <>
          {policyReq.data.is_demo_notice && (
            <section className="panel form-panel" role="note" style={{ borderLeft: '4px solid #b45309', background: '#fffbeb' }}>
              <strong style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem' }}>
                <ShieldAlert size={18} color="#b45309" aria-hidden="true" /> Lưu ý bản Demo đồ án
              </strong>
              <p className="muted" style={{ margin: '0.35rem 0 0' }}>{policyReq.data.demo_disclaimer}</p>
            </section>
          )}
          <div style={{ display: 'grid', gap: '1rem' }}>
            {policyReq.data.sections.map(section => (
              <section key={section.key} className="panel form-panel">
                <h2 style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem', marginTop: 0 }}>
                  <FileText size={18} aria-hidden="true" /> {section.title}
                </h2>
                <p className="muted" style={{ marginTop: 0 }}>{section.summary}</p>
                <ul style={{ margin: 0, paddingLeft: '1.25rem', display: 'grid', gap: '0.4rem' }}>
                  {section.bullets.map(bullet => <li key={bullet}>{bullet}</li>)}
                </ul>
              </section>
            ))}
          </div>
          {isMember && consentReq.data && (
            <section className="panel form-panel" aria-label="Xác nhận chính sách">
              {consentReq.data.accepted ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', color: '#1b5e3c' }}>
                  <CheckCircle2 size={20} aria-hidden="true" />
                  <div>
                    <strong>Bạn đã xác nhận Chính sách hội viên phiên bản {consentReq.data.current_version}</strong>
                    {consentReq.data.accepted_at && (
                      <div className="muted">
                        Thời điểm xác nhận: {formatDate(consentReq.data.accepted_at)} · {formatTime(consentReq.data.accepted_at)}
                      </div>
                    )}
                  </div>
                </div>
              ) : (
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', flexWrap: 'wrap' }}>
                  <div>
                    <strong>Chưa xác nhận phiên bản {consentReq.data.current_version}</strong>
                    <p className="muted" style={{ margin: '0.25rem 0 0' }}>
                      Tài khoản cũ không tự động bị đánh dấu đã đồng ý. Bạn có thể đọc và xác nhận tại đây hoặc trước khi tạo giao dịch mua gói mới.
                    </p>
                  </div>
                  <button
                    type="button"
                    className="button primary"
                    disabled={submitting}
                    onClick={() => void acceptPolicy()}
                  >
                    {submitting ? 'Đang lưu…' : `Tôi đã đọc và đồng ý (${policyReq.data.version})`}
                  </button>
                </div>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );

  return session ? content : <main className="content" style={{ maxWidth: 920, margin: '0 auto', padding: '1.5rem' }}>{content}</main>;
}
