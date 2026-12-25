import React, { useCallback, useEffect, useRef, useState } from 'react';
import { EmptyState, LoadingState, StatusBanner } from '../components/FeedbackStates';
import ReadableRecord from '../components/ReadableRecord';
import useBusinessDataRefresh from '../hooks/useBusinessDataRefresh';

const CONFIG = {
  knowledge: { title: 'Company Knowledge Base', endpoints: [['Documents', '/knowledge/documents', 'documents']] },
  communications: { title: 'Outreach and Communication', endpoints: [
    ['Contacts', '/contacts', 'contacts'], ['Conversations', '/communications/conversations', 'conversations'], ['Templates', '/templates', 'templates'],
  ] },
  followups: { title: 'Follow-ups and Escalations', endpoints: [
    ['Contacts', '/contacts', 'contacts'], ['Follow-ups', '/follow-ups', 'follow_ups'], ['Escalations', '/escalations', 'escalations'], ['Internal reminders', '/follow-ups/reminders', 'reminders'],
  ] },
  deals: { title: 'Deal Pipeline', endpoints: [['Deals', '/deals', 'deals'], ['Contacts', '/contacts', 'contacts']] },
  proposals: { title: 'Proposals and Negotiation', endpoints: [['Deals', '/deals', 'deals']] },
};

function asArray(data, key) {
  if (!Array.isArray(data?.[key])) {
    throw new Error(`Unexpected response: expected ${key} to be an array.`);
  }
  return data[key];
}

export default function BusinessModulePage({ module, api, currentUser, demoMode, onAskAssistant }) {
  const config = CONFIG[module];
  const [sections, setSections] = useState({});
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [fields, setFields] = useState({});
  const [detail, setDetail] = useState(null);
  const [versions, setVersions] = useState([]);
  const [eligibleProjects, setEligibleProjects] = useState([]);
  const [teamMembers, setTeamMembers] = useState([]);
  const [reviewNote, setReviewNote] = useState('');
  const [pipelineStages, setPipelineStages] = useState([]);
  const [pipelineStageOrder, setPipelineStageOrder] = useState([]);
  const [pipelineStagesError, setPipelineStagesError] = useState('');
  const [deliveryReadiness, setDeliveryReadiness] = useState(null);
  const sourceLoadKey = useRef('');
  const draftRequestKey = useRef(null);

  const refresh = useCallback(async () => {
    if (!config) return;
    setLoading(true);
    setError('');
    const results = await Promise.all(config.endpoints.map(async ([label, path, key]) => {
      try {
        const response = await api.get(path);
        return [label, asArray(response, key), null];
      } catch (requestError) {
        return [label, [], requestError?.message || 'This feature is unavailable.'];
      }
    }));
    if (['communications', 'followups', 'deals', 'proposals'].includes(module)) {
      try {
        const projects = await api.get('/projects/search?qualifying_status=approved&limit=100');
        setEligibleProjects(Array.isArray(projects) ? projects : []);
      } catch {
        setEligibleProjects([]);
      }
    }
    if (module === 'communications') {
      try { setDeliveryReadiness(await api.get('/communications/delivery-status')); }
      catch { setDeliveryReadiness(null); }
    }
    if (module === 'deals' && currentUser?.role === 'admin') {
      try {
        const members = await api.get(demoMode ? '/demo/users' : '/users');
        setTeamMembers(Array.isArray(members) ? members : asArray(members, 'users'));
      } catch {
        setTeamMembers([]);
      }
    }
    if (module === 'deals') {
      try {
        const pipeline = await api.get('/deals/pipeline/stages');
        if (!Array.isArray(pipeline?.stages) || !Array.isArray(pipeline?.open_stage_order)) {
          throw new Error('Unexpected response from /deals/pipeline/stages.');
        }
        setPipelineStages(pipeline.stages);
        setPipelineStageOrder(pipeline.open_stage_order);
        setPipelineStagesError('');
      } catch (requestError) {
        setPipelineStages([]);
        setPipelineStageOrder([]);
        setPipelineStagesError(requestError?.message || 'Pipeline stages are unavailable.');
      }
    }
    if (module === 'proposals') {
      const deals = results.find(([label]) => label === 'Deals')?.[1] || [];
      const dealId = fields.dealId || deals.find((deal) => deal.id === selectedId)?.id || (demoMode ? deals[0]?.id : '');
      if (dealId) {
        try {
          const response = await api.get(`/deals/${encodeURIComponent(dealId)}/proposals`);
          results.push(['Proposals', asArray(response, 'proposals'), null]);
        } catch (requestError) {
          results.push(['Proposals', [], requestError?.message || 'Proposal listing unavailable.']);
        }
      }
    }
    setSections(Object.fromEntries(results.map(([label, records, failure]) => [label, { records, failure }])));
    const failures = results.filter(([, , failure]) => failure);
    if (failures.length === results.length) setError(failures.map(([label, , failure]) => `${label}: ${failure}`).join(' '));
    setLoading(false);
  }, [api, config, currentUser?.role, demoMode, fields.dealId, module, selectedId]);

  useEffect(() => { refresh(); }, [refresh]);
  useBusinessDataRefresh(refresh, {
    knowledge: ['knowledge'], communications: ['communications', 'followups', 'notifications', 'dashboard'],
    followups: ['followups', 'communications', 'notifications', 'dashboard'],
    deals: ['deals', 'proposals', 'notifications', 'dashboard'],
    proposals: ['proposals', 'deals', 'notifications', 'dashboard'],
  }[module] || []);

  useEffect(() => {
    if (module !== 'knowledge' || loading || !api) return;
    const params = new URLSearchParams(window.location.search);
    const documentId = params.get('documentId');
    const versionId = params.get('versionId');
    if (!documentId || sourceLoadKey.current === `${documentId}:${versionId || ''}`) return;
    const visible = (sections.Documents?.records || []).some((item) => item.id === documentId);
    if (!visible) return;
    sourceLoadKey.current = `${documentId}:${versionId || ''}`;
    setSelectedId(documentId);
    Promise.all([
      api.get(`/knowledge/documents/${encodeURIComponent(documentId)}`),
      api.get(`/knowledge/documents/${encodeURIComponent(documentId)}/versions`),
    ]).then(([document, history]) => {
      const versionsForDocument = Array.isArray(history?.versions) ? history.versions : [];
      setVersions(versionsForDocument);
      setDetail({ ...document, selected_version: versionsForDocument.find((item) => item.id === versionId) || null });
      setNotice('Opened the source document and its available version history.');
    }).catch(() => {
      setError('This source is no longer available to your account.');
      sourceLoadKey.current = '';
    });
  }, [api, loading, module, sections]);

  const setField = (key) => (event) => setFields((current) => ({ ...current, [key]: event.target.value }));
  const showResult = (result) => {
    setDetail(result);
    setNotice('The backend accepted the operation. Review the returned status and refresh to confirm persisted state.');
  };
  const perform = async (path, payload, method = 'post') => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await api[method](path, payload);
      showResult(result);
      await refresh();
    } catch (requestError) {
      setError(requestError?.message || 'The request was not completed.');
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };
  const loadDetail = async (path) => {
    setError(''); setNotice('');
    try { const result = await api.get(path); setDetail(result); }
    catch (requestError) { setError(requestError?.message || 'Record details are unavailable.'); }
  };
  const uploadDocument = async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const file = form.elements.namedItem('knowledge-file')?.files?.[0];
    const title = form.elements.namedItem('knowledge-title')?.value?.trim();
    if (!file || !title) { setError('Choose a PDF or DOCX file and enter a title.'); return; }
    if (!/\.(pdf|docx)$/i.test(file.name) || file.size > 10 * 1024 * 1024) {
      setError('Choose a PDF or DOCX file no larger than 10 MiB.'); return;
    }
    const body = new FormData(); body.append('title', title); body.append('file', file);
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await api.post('/knowledge/documents', body);
      setDetail(result); setNotice('Document uploaded to the private organization Knowledge Base and queued for processing.');
      form.reset(); await refresh();
    } catch (requestError) { setError(requestError?.message || 'Document upload failed.'); }
    finally { setBusy(false); }
  };

  if (!config) return <section className="panel"><h2>Unknown workspace module</h2></section>;
  const lists = Object.entries(sections).filter(([label]) => !(module === 'deals' && label === 'Pipeline stages'));
  const selectedRecord = lists.flatMap(([, value]) => value.records).find((record) => record.id === selectedId);
  const selected = selectedRecord || (demoMode ? lists.flatMap(([, value]) => value.records)[0] : null);
  const pricingCapability = currentUser?.capabilities?.includes('review_pricing') === true;
  const canManage = ['admin', 'team_manager', 'employee'].includes(currentUser?.role);
  const isAdmin = currentUser?.role === 'admin';
  const canReview = pricingCapability && Boolean(currentUser?.id);
  const dealRecords = sections.Deals?.records || [];
  const nextOpenStage = (deal) => {
    if (!deal || String(deal.status).toLowerCase() !== 'open') return null;
    const index = pipelineStageOrder.indexOf(String(deal.stage || '').toUpperCase());
    return index >= 0 ? pipelineStageOrder[index + 1] || null : null;
  };
  const stageTitle = (stage) => String(stage || '').toLowerCase().split('_').map((part) => part.charAt(0).toUpperCase() + part.slice(1)).join(' ');

  const projectId = fields.projectId || (demoMode ? 'demo-opportunity-1' : '');
  const proposalDealId = fields.dealId || (selected && sections.Deals?.records.some((item) => item.id === selected.id) ? selected.id : '') || (demoMode ? sections.Deals?.records[0]?.id || '' : '');
  const projectContacts = (sections.Contacts?.records || []).filter((contact) => !projectId || contact.project_id === projectId);
  const contactId = fields.contactId || (demoMode ? projectContacts[0]?.id || sections.Contacts?.records[0]?.id || '' : '');
  const activeEmailTemplates = (sections.Templates?.records || []).filter((template) => template.is_active !== false && (!template.channel || template.channel === 'email') && (!template.template_type || template.template_type === 'introduction'));
  const selectedEmailTemplate = activeEmailTemplates.find((template) => template.id === fields.templateId) || null;
  const selectedContact = projectContacts.find((contact) => contact.id === contactId) || null;
  const selectedProject = eligibleProjects.find((project) => project.id === projectId) || null;
  const selectedDeal = dealRecords.find((deal) => deal.id === proposalDealId) || null;
  const selectedProposal = sections.Proposals?.records.find((proposal) => proposal.id === selectedId) || null;
  const assistantPrompt = (() => {
    if (demoMode) return '';
    if (module === 'knowledge' && selected) {
      return `Answer my question about the selected approved Knowledge Base document, "${selected.title || selected.name || 'selected document'}", using authorized local retrieval only. Do not send document contents externally.`;
    }
    if (module === 'communications' && selectedProject) {
      return `Prepare a personalized outreach draft for "${selectedProject.title || selectedProject.id}" using verified authorized contact details and project requirements. Save a draft only; do not send a message.`;
    }
    if (module === 'followups' && selectedProject) {
      return `Review the authorized communication and follow-up status for "${selectedProject.title || selectedProject.id}". Report the permitted next action and stop conditions; do not send anything.`;
    }
    if (module === 'deals' && selected) {
      return `Summarize the saved deal "${selected.title || selected.id}" and recommend its next internal action from recorded evidence. Do not make a commercial commitment or close it.`;
    }
    if (module === 'proposals' && (selectedProposal || selectedDeal)) {
      const record = selectedProposal || selectedDeal;
      return `Review the saved proposal or deal "${record.title || record.id}" and identify supported next steps and missing evidence. Do not invent pricing, timelines, or terms.`;
    }
    return '';
  })();
  const latestDraft = detail?.message?.direction === 'outbound' && detail?.message?.delivery_status === 'manual_pending'
    ? { message: detail.message, conversation: detail.conversation }
    : Array.isArray(detail?.messages) && detail?.conversation
      ? (() => { const message = [...detail.messages].reverse().find((row) => row.direction === 'outbound' && row.delivery_status === 'manual_pending' && !row.sent_at); return message ? { message, conversation: detail.conversation } : null; })()
      : null;
  const prepareOutreachDraft = async () => {
    if (!draftRequestKey.current) draftRequestKey.current = `outreach-${window.crypto?.randomUUID?.() || Date.now()}`;
    if (!busyRef.current) {
      busyRef.current = true; setBusy(true); setError(''); setNotice('');
      try {
        const result = await api.post(`/communications/outreach/${encodeURIComponent(projectId)}`, {
          contact_id: contactId,
          channel: 'email',
          ...(selectedEmailTemplate ? { template_id: selectedEmailTemplate.id } : {}),
          ...(String(fields.subject || '').trim() ? { subject: String(fields.subject).trim() } : {}),
          ...(String(fields.messageBody || '').trim() ? { body: String(fields.messageBody).trim() } : {}),
          context: { purpose: String(fields.outreachPurpose || 'Project introduction').trim() },
          draft_only: true,
          mark_manual_sent: false,
          idempotency_key: draftRequestKey.current,
        });
        setDetail(result); setNotice('Email draft saved. No message was sent.'); draftRequestKey.current = null;
        await refresh();
      } catch (requestError) { setError(requestError?.message || 'The draft was not saved.'); }
      finally { busyRef.current = false; setBusy(false); }
    }
  };
  const dispatchDraft = async () => {
    if (!latestDraft || !deliveryReadiness?.reviewed_admin_send_available || !isAdmin) return;
    const email = selectedContact?.email || detail?.contact?.email;
    if (!window.confirm(`Send this reviewed email to ${email || 'the verified contact'}? This will contact an external recipient.`)) return;
    if (busyRef.current) return;
    busyRef.current = true; setBusy(true); setError(''); setNotice('');
    try {
      const result = await api.post(`/communications/conversations/${encodeURIComponent(latestDraft.conversation.id)}/drafts/${encodeURIComponent(latestDraft.message.id)}/dispatch`, {
        confirmed: true,
        idempotency_key: `reviewed-email-${latestDraft.message.id}`,
      });
      setDetail(result);
      const status = result?.message?.delivery_status;
      setNotice(status === 'delivered' ? 'The provider confirmed delivery.' : status === 'sent' ? 'The provider accepted the email; inbox delivery is not confirmed.' : 'The provider did not confirm delivery. Check communication history before retrying.');
      await refresh();
    } catch (requestError) { setError(requestError?.message || 'Email delivery could not be confirmed. Check communication history before retrying.'); }
    finally { busyRef.current = false; setBusy(false); }
  };
  return (
    <section className="panel" aria-label={config.title}>
      <div className="panel-header">
        <div><h2 className="panel-title">{config.title}</h2>
          <p className="muted-text">{demoMode ? 'Local demonstration with synthetic, process-local data.' : 'Uses the configured backend; unavailable features stay unavailable.'}</p>
        </div>
        <div className="business-module-actions business-module-header-actions">
          {assistantPrompt && <button className="secondary-btn" type="button" onClick={() => onAskAssistant?.(assistantPrompt)}>Continue with AI</button>}
          <button className="secondary-btn" type="button" onClick={refresh} disabled={loading || busy}>Refresh</button>
        </div>
      </div>
      {module === 'communications' && <p role="note">Drafts are never sent during preparation. External delivery is available only when the server and organization gates permit it and an Admin explicitly confirms.</p>}
      {module === 'knowledge' && <p role="note">{demoMode ? 'Demo documents are read-only synthetic records.' : 'Files remain in private organization storage. Only approved, successfully processed versions are downloadable or available to assistant retrieval.'}</p>}
      {module === 'followups' && <p role="note">Reminder acknowledgement, notification read, and escalation resolution are separate actions. Live scheduling is disabled.</p>}
      {module === 'proposals' && <p role="note">Pricing decisions require the explicit review capability. Proposal acceptance does not close a deal.</p>}
      {module === 'deals' && <p role="note">Stages and forward transitions come from the authenticated backend. Won/Lost closure, hold, resume and reopening require their explicit audited actions.</p>}
      <StatusBanner type="error" message={error} />
      <StatusBanner type="success" message={notice} />
      {loading && <LoadingState message={`Loading ${config.title.toLowerCase()}...`} />}
      {module === 'deals' && !loading && <section className="deal-pipeline-board" aria-label="Deal pipeline board">
        {pipelineStagesError ? <p role="status">Pipeline board unavailable: {pipelineStagesError}</p> : pipelineStages.length === 0 ? <EmptyState title="Pipeline stages unavailable" message="The backend did not return canonical deal stages." /> : pipelineStages.map(({ stage, category }) => {
          const laneDeals = dealRecords.filter((deal) => String(deal.stage || '').toUpperCase() === stage);
          return <section className="deal-stage-column" key={stage} aria-label={`${stageTitle(stage)} stage`}>
            <header><h3>{stageTitle(stage)}</h3><span>{laneDeals.length}</span></header>
            <div className="deal-stage-cards">
              {laneDeals.length === 0 ? <p className="deal-stage-empty">No deals</p> : laneDeals.map((deal) => {
                const owner = teamMembers.find((member) => member.id === deal.owner_user_id);
                const nextStage = nextOpenStage(deal);
                return <article className={`deal-kanban-card ${selectedId === deal.id ? 'selected' : ''}`} key={deal.id}>
                  <button className="deal-kanban-select" type="button" aria-pressed={selectedId === deal.id} onClick={() => { setSelectedId(deal.id); setDetail(null); }}>
                    <strong>{deal.title || 'Untitled deal'}</strong>
                    <span>{owner?.full_name || owner?.email || (deal.owner_user_id ? 'Assigned owner' : 'Unassigned')}</span>
                    <span>{deal.status ? stageTitle(deal.status) : stageTitle(category)}</span>
                    {deal.next_action && <small>Next: {deal.next_action}</small>}
                    {deal.expected_close_at && <small>Expected close: {new Date(deal.expected_close_at).toLocaleDateString()}</small>}
                  </button>
                  {canManage && nextStage && <button className="deal-advance-button" type="button" disabled={busy} aria-label={`Advance ${deal.title} to ${stageTitle(nextStage)}`} onClick={() => perform(`/deals/${encodeURIComponent(deal.id)}/stage`, { stage: nextStage }, 'patch')}>Advance to {stageTitle(nextStage)} →</button>}
                </article>;
              })}
            </div>
          </section>;
        })}
      </section>}
      {!demoMode && ['communications', 'followups', 'deals', 'proposals'].includes(module) && <div className="form-group" style={{ maxWidth: 640 }}>
        <label htmlFor="business-project-select">Approved organization opportunity</label>
        <select id="business-project-select" value={fields.projectId || ''} onChange={(event) => setFields((current) => ({ ...current, projectId: event.target.value, contactId: '', dealContact: '' }))}>
          <option value="">Select an approved opportunity</option>{eligibleProjects.map((item) => <option key={item.id} value={item.id}>{item.title || 'Untitled opportunity'}</option>)}
        </select>
        {!eligibleProjects.length && <small className="muted-text">No approved opportunity is available. Private intake records are not assignable.</small>}
      </div>}
      {!loading && module !== 'deals' && lists.map(([label, value]) => (
        <section key={label} aria-label={label} className="business-module-section">
          <h3>{label} <span className="muted-text">({value.records.length})</span></h3>
          {value.failure ? <p role="status">{label} unavailable: {value.failure}</p> : value.records.length === 0 ?
            <EmptyState title={`No ${label.toLowerCase()} available`} message="No backend records were returned." /> :
            <div className="business-record-list">{value.records.map((record) => (
              <button type="button" className="business-record" key={record.id || JSON.stringify(record)}
                aria-pressed={record.id === selectedId} onClick={() => { setSelectedId(record.id || ''); setDetail(null); }}>
                <strong>{record.title || record.name || record.subject || 'Untitled record'}</strong>
                <span>{record.status || record.stage || record.role || ''}</span>
              </button>
            ))}</div>}
        </section>
      ))}

      {selected && <section className="business-module-detail" aria-label="Selected record details">
        <h3>Selected record</h3><ReadableRecord value={detail || selected} />
        {module === 'communications' && sections.Conversations?.records.some((item) => item.id === selected.id) &&
          <button type="button" disabled={busy} onClick={() => loadDetail(`/communications/conversations/${encodeURIComponent(selected.id)}`)}>Load conversation history</button>}
        {module === 'deals' && sections.Deals?.records.some((item) => item.id === selected.id) && <div className="business-module-actions">
          <button type="button" disabled={busy} onClick={() => loadDetail(`/deals/${encodeURIComponent(selected.id)}/history`)}>Load deal history</button>
          <button type="button" disabled={busy} onClick={() => loadDetail(`/deals/${encodeURIComponent(selected.id)}/ownership-history`)}>Load ownership history</button>
          <button type="button" disabled={busy} onClick={() => loadDetail(`/deals/${encodeURIComponent(selected.id)}/activities`)}>Load activities</button>
          <button type="button" disabled={busy} onClick={() => loadDetail(`/deals/${encodeURIComponent(selected.id)}/notes`)}>Load notes</button>
        </div>}
      </section>}

      {module === 'knowledge' && <div className="business-module-actions">
        {!demoMode && ['admin', 'employee', 'team_manager'].includes(currentUser?.role) && <form onSubmit={uploadDocument}>
          <h3>Upload a private document</h3>
          <label htmlFor="knowledge-title">Document title</label><input id="knowledge-title" name="knowledge-title" required maxLength={200} />
          <label htmlFor="knowledge-file">PDF or DOCX · up to 10 MiB</label><input id="knowledge-file" name="knowledge-file" type="file" accept="application/pdf,.pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,.docx" required />
          <button type="submit" disabled={busy}>Upload document</button>
        </form>}
        {selected?.id && <>
        <button type="button" disabled={busy} onClick={() => loadDetail(`/knowledge/documents/${encodeURIComponent(selected.id)}`)}>Load document details</button>
        <button type="button" disabled={busy} onClick={async () => {
          try { const result = await api.get(`/knowledge/documents/${encodeURIComponent(selected.id)}/versions`); setVersions(result.versions || []); setDetail(result); setNotice(`Loaded ${(result.versions || []).length} document version(s).`); }
          catch (requestError) { setError(requestError?.message || 'Version history unavailable.'); }
        }}>Load document versions</button>
        <button type="button" disabled={busy} onClick={() => loadDetail(`/knowledge/documents/${encodeURIComponent(selected.id)}/review-events`)}>Load review history</button>
        <label htmlFor="knowledge-review-note">Review note</label><input id="knowledge-review-note" value={reviewNote} onChange={(event) => setReviewNote(event.target.value)} maxLength={1000} />
        {versions.map((version) => <div className="business-module-actions" key={version.id}>
          <span>v{version.version_number} · {version.processing_status} · {version.approval_status}</span>
          {currentUser?.role === 'admin' && version.approval_status === 'pending' && <>
            <button type="button" disabled={busy || version.processing_status !== 'completed' || !reviewNote.trim()} onClick={() => perform(`/knowledge/documents/${encodeURIComponent(selected.id)}/versions/${encodeURIComponent(version.id)}/approve`, { notes: reviewNote.trim() })}>Approve processed version</button>
            <button type="button" disabled={busy || !reviewNote.trim()} onClick={() => perform(`/knowledge/documents/${encodeURIComponent(selected.id)}/versions/${encodeURIComponent(version.id)}/reject`, { notes: reviewNote.trim() })}>Reject version</button>
          </>}
          <button type="button" disabled={busy || version.approval_status !== 'approved' || version.processing_status !== 'completed'} onClick={async () => {
            try { const blob = await api.getBlob(`/knowledge/versions/${encodeURIComponent(version.id)}/download`); const url = URL.createObjectURL(blob); const anchor = document.createElement('a'); anchor.href = url; anchor.download = version.original_filename || 'approved-document'; anchor.click(); URL.revokeObjectURL(url); setNotice('Downloaded the approved completed version.'); }
            catch (requestError) { setError(requestError?.message || 'Approved version download unavailable.'); }
          }}>Download approved version {version.version_number}</button>
        </div>)}
        </>}
      </div>}

      {module === 'communications' && canManage && <div className="business-module-actions">
        <h3>Contact and communication actions</h3>
        <p role="status">{deliveryReadiness?.message || 'Email delivery status is unavailable. Draft preparation remains available; delivery capability could not be verified.'}</p>
        {deliveryReadiness?.organization_automatic_mode && <p className="muted-text">Organization policy permits automatic email for eligible operations. Draft preparation below still does not send.</p>}
        <label htmlFor="contact-name">Contact name</label><input id="contact-name" value={fields.contactName || ''} onChange={setField('contactName')} maxLength={200} />
        <label htmlFor="contact-email">Contact email (optional)</label><input id="contact-email" type="email" value={fields.contactEmail || ''} onChange={setField('contactEmail')} />
        <button type="button" disabled={busy || !projectId || !(fields.contactName || '').trim()} onClick={() => perform('/contacts', { project_id: projectId, name: fields.contactName.trim(), email: fields.contactEmail || undefined })}>Create contact</button>
        {!demoMode && <><label htmlFor="outreach-contact">Authorized project contact</label><select id="outreach-contact" value={fields.contactId || ''} onChange={setField('contactId')}><option value="">Select a contact</option>{projectContacts.map((contact) => <option key={contact.id} value={contact.id}>{contact.name}{contact.email ? ` · ${contact.email}` : ''}{contact.is_verified ? ' · verified' : ' · unverified'}{contact.opted_out ? ' · opted out' : ''}</option>)}</select></>}
        {selectedContact && <p role="note">Recipient status: {selectedContact.is_verified && selectedContact.email ? `verified (${selectedContact.email})` : 'email is missing or unverified'}{selectedContact.opted_out ? ' · contact opted out' : ''}</p>}
        {selected && sections.Contacts?.records.some((item) => item.id === selected.id) && <>
          <button type="button" disabled={busy} onClick={() => perform(`/contacts/${encodeURIComponent(selected.id)}`, { is_verified: true }, 'patch')}>Verify selected contact</button>
          <button type="button" disabled={busy} onClick={() => perform(`/contacts/${encodeURIComponent(selected.id)}`, { opted_out: true }, 'patch')}>Opt selected contact out</button>
        </>}
        <label htmlFor="outreach-template">Email template</label><select id="outreach-template" value={fields.templateId || ''} onChange={setField('templateId')}><option value="">Write a custom draft</option>{activeEmailTemplates.map((template) => <option key={template.id} value={template.id}>{template.name} · v{template.version || 1}</option>)}</select>
        {selectedEmailTemplate && <button type="button" disabled={busy || !contactId} onClick={async () => {
          setError(''); setNotice('');
          try { const preview = await api.post(`/templates/${encodeURIComponent(selectedEmailTemplate.id)}/preview`, { project_id: projectId, contact_id: contactId, context: { contact_name: selectedContact?.name || fields.contactName || '' } }); setFields((current) => ({ ...current, subject: preview.rendered_subject || '', messageBody: preview.rendered_body || '' })); setNotice(`Previewed ${selectedEmailTemplate.name} v${preview.version}. Review and edit before saving.`); }
          catch (requestError) { setError(requestError?.message || 'Template preview failed.'); }
        }}>Preview selected template</button>}
        {currentUser?.role === 'admin' && <>
          <h4>Create template</h4><label htmlFor="template-name">Template name</label><input id="template-name" value={fields.templateName || ''} onChange={setField('templateName')} maxLength={150} />
          <label htmlFor="template-subject">Template subject</label><input id="template-subject" value={fields.templateSubject || ''} onChange={setField('templateSubject')} maxLength={300} />
          <label htmlFor="template-body">Template body</label><textarea id="template-body" value={fields.templateBody || ''} onChange={setField('templateBody')} maxLength={8000} />
          <button type="button" disabled={busy || !(fields.templateName || '').trim() || !(fields.templateBody || '').trim()} onClick={() => perform('/templates', { name: fields.templateName.trim(), template_type: 'introduction', channel: 'email', subject_template: fields.templateSubject || undefined, body_template: fields.templateBody, requires_approved_knowledge: true, is_active: true })}>Save template</button>
        </>}
        {selected && sections.Conversations?.records.some((item) => item.id === selected.id) && <>
          <label htmlFor="conversation-message">Manual conversation message</label><textarea id="conversation-message" value={fields.conversationMessage || ''} onChange={setField('conversationMessage')} maxLength={4000} />
          <button type="button" disabled={busy || !(fields.conversationMessage || '').trim()} onClick={() => perform(`/communications/conversations/${encodeURIComponent(selected.id)}/messages`, { channel: 'email', message_kind: 'manual_log', body: fields.conversationMessage.trim(), mark_manual_sent: false, idempotency_key: `local-message-${Date.now()}` })}>Prepare conversation message</button>
        </>}
        <label htmlFor="outreach-purpose">Purpose</label><input id="outreach-purpose" value={fields.outreachPurpose || ''} onChange={setField('outreachPurpose')} maxLength={500} placeholder="e.g. introduce relevant services" />
        <label htmlFor="outreach-subject">Email subject</label><input id="outreach-subject" value={fields.subject || ''} onChange={setField('subject')} maxLength={300} />
        <label htmlFor="outreach-body">Email draft body</label><textarea id="outreach-body" value={fields.messageBody || ''} onChange={setField('messageBody')} maxLength={12000} />
        <button type="button" disabled={busy || !projectId || !contactId || (!selectedEmailTemplate && !(fields.messageBody || '').trim()) || Boolean(selectedContact?.opted_out)} onClick={prepareOutreachDraft}>{demoMode ? 'Prepare synthetic email draft' : 'Save email draft for review'}</button>
        <p role="note">Saving a draft never sends an email. Provider delivery requires a verified recipient, enabled server configuration and explicit Admin confirmation.</p>
        {latestDraft && <section aria-label="Saved email draft"><h4>Saved draft</h4><p>Recipient: {latestDraft.conversation?.id ? (selectedContact?.email || detail?.contact?.email || 'see authorized contact record') : 'unavailable'}</p><p>Subject: {latestDraft.message.subject || 'Not specified'}</p><p>Status: {latestDraft.message.delivery_status}</p><button type="button" disabled={busy || !isAdmin || !deliveryReadiness?.reviewed_admin_send_available || !(selectedContact?.is_verified || detail?.contact?.is_verified) || Boolean(selectedContact?.opted_out || detail?.contact?.opted_out)} onClick={dispatchDraft}>Send reviewed email</button></section>}
      </div>}

      {module === 'followups' && canManage && <div className="business-module-actions">
        <h3>Follow-up actions</h3>
        <label htmlFor="followup-contact">{demoMode ? 'Contact ID' : 'Contact'}</label>{demoMode ? <input id="followup-contact" value={fields.contactId || contactId} onChange={setField('contactId')} required /> : <select id="followup-contact" value={fields.contactId || contactId} onChange={setField('contactId')} required><option value="">Select a contact</option>{projectContacts.map((contact) => <option key={contact.id} value={contact.id}>{contact.name || contact.email || 'Contact'}</option>)}</select>}
        <label htmlFor="followup-body">Follow-up note</label><textarea id="followup-body" value={fields.followupBody || ''} onChange={setField('followupBody')} />
        <label htmlFor="followup-due">Due at (local time; blank schedules 72 hours from now)</label><input id="followup-due" type="datetime-local" value={fields.followupDue || ''} onChange={setField('followupDue')} />
        <button type="button" disabled={busy || !projectId || !(fields.contactId || contactId) || !(fields.followupBody || '').trim()} onClick={() => perform('/follow-ups', { project_id: projectId, contact_id: fields.contactId || contactId, ...(fields.followupDue ? { due_at: new Date(fields.followupDue).toISOString() } : { interval_hours: 72 }), body: fields.followupBody.trim(), mode: 'manual', channel: 'email', idempotency_key: `followup-${window.crypto?.randomUUID?.() || Date.now()}` })}>Create manual follow-up</button>
        {selected && sections['Internal reminders']?.records.some((item) => item.id === selected.id) && <button type="button" disabled={busy || selected.is_read} onClick={() => perform(`/follow-ups/reminders/${encodeURIComponent(selected.id)}/read`, {}, 'patch')}>Acknowledge reminder</button>}
        {selected && sections.Escalations?.records.some((item) => item.id === selected.id) && <>
          <button type="button" disabled={busy || selected.status === 'resolved'} onClick={() => perform(`/escalations/${encodeURIComponent(selected.id)}/acknowledge`, {})}>Acknowledge escalation</button>
          <button type="button" disabled={busy || selected.status === 'resolved' || !(fields.resolution || '').trim()} onClick={() => perform(`/escalations/${encodeURIComponent(selected.id)}/resolve`, { resolution: fields.resolution.trim() })}>Resolve escalation</button>
          <label htmlFor="escalation-resolution">Resolution note</label><input id="escalation-resolution" value={fields.resolution || ''} onChange={setField('resolution')} maxLength={1000} />
        </>}
        {selected && sections['Follow-ups']?.records.some((item) => item.id === selected.id) && <>
          <button type="button" disabled={busy || ['cancelled', 'stopped', 'completed'].includes(String(selected.status).toLowerCase())} onClick={() => { if (window.confirm('Cancel this follow-up? No message will be sent.')) return perform(`/follow-ups/${encodeURIComponent(selected.id)}/cancel`, { reason: 'Cancelled by an authorized user.' }); }}>Cancel selected follow-up</button>
          <button type="button" disabled={busy || selected.status !== 'pending'} onClick={() => perform(`/follow-ups/${encodeURIComponent(selected.id)}/approve`, { execute: false })}>Approve internal follow-up</button>
        </>}
        <p role="note">Scheduling workers and external follow-up execution remain disabled. Approvals record internal state only.</p>
        {!demoMode && <fieldset><legend>Create an internal escalation</legend>
          <label htmlFor="escalation-reason">Reason</label><select id="escalation-reason" value={fields.escalationReason || 'client_response_attention'} onChange={setField('escalationReason')}><option value="overdue_follow_up">Overdue follow-up</option><option value="repeated_delivery_failure">Repeated delivery failure</option><option value="unassigned_opportunity">Unassigned opportunity</option><option value="client_response_attention">Client response needs attention</option><option value="long_inactive_opportunity">Long-inactive opportunity</option></select>
          <label htmlFor="escalation-severity">Severity</label><select id="escalation-severity" value={fields.escalationSeverity || 'medium'} onChange={setField('escalationSeverity')}><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option><option value="critical">Critical</option></select>
          <label htmlFor="escalation-details">Details</label><textarea id="escalation-details" value={fields.escalationDetails || ''} onChange={setField('escalationDetails')} maxLength={1000} />
          <button type="button" disabled={busy || !projectId || !(fields.escalationDetails || '').trim()} onClick={() => perform('/escalations', { project_id: projectId, reason: fields.escalationReason || 'client_response_attention', severity: fields.escalationSeverity || 'medium', details: fields.escalationDetails.trim() })}>Create internal escalation</button>
        </fieldset>}
      </div>}

      {module === 'deals' && canManage && <div className="business-module-actions">
        <h3>Deal actions</h3>
        <label htmlFor="deal-title">Deal title</label><input id="deal-title" value={fields.dealTitle || ''} onChange={setField('dealTitle')} maxLength={200} />
        <label htmlFor="deal-contact">{demoMode ? 'Contact ID' : 'Contact'}</label>{demoMode ? <input id="deal-contact" value={fields.dealContact || contactId} onChange={setField('dealContact')} /> : <select id="deal-contact" value={fields.dealContact || ''} onChange={setField('dealContact')}><option value="">Select a contact for this opportunity</option>{projectContacts.map((contact) => <option key={contact.id} value={contact.id}>{contact.name || contact.email || 'Contact'}</option>)}</select>}
        <button type="button" disabled={busy || !(fields.dealTitle || '').trim() || !(fields.dealContact || contactId)} onClick={() => perform('/deals', { project_id: projectId, contact_id: fields.dealContact || contactId, title: fields.dealTitle.trim() })}>Create deal</button>
        {selected && sections.Deals?.records.some((item) => item.id === selected.id) && <>
          <label htmlFor="deal-edit-title">Update title</label><input id="deal-edit-title" value={fields.dealEditTitle ?? selected.title ?? ''} onChange={setField('dealEditTitle')} maxLength={200} />
          <label htmlFor="deal-edit-description">Description</label><textarea id="deal-edit-description" value={fields.dealDescription ?? selected.description ?? ''} onChange={setField('dealDescription')} maxLength={4000} />
          <label htmlFor="deal-next-action">Next action</label><input id="deal-next-action" value={fields.nextAction ?? selected.next_action ?? ''} onChange={setField('nextAction')} maxLength={500} />
          <button type="button" disabled={busy || !String(fields.dealEditTitle ?? selected.title ?? '').trim()} onClick={() => perform(`/deals/${encodeURIComponent(selected.id)}`, { title: String(fields.dealEditTitle ?? selected.title ?? '').trim(), description: fields.dealDescription ?? selected.description ?? null, next_action: fields.nextAction ?? selected.next_action ?? null }, 'patch')}>Save deal details</button>
          {isAdmin && <fieldset><legend>Reassign deal owner</legend><label htmlFor="deal-owner">Organization member</label><select id="deal-owner" value={fields.dealOwner || ''} onChange={setField('dealOwner')}><option value="">Select an active member</option>{teamMembers.filter((member) => member.id && member.is_active !== false).map((member) => <option key={member.id} value={member.id}>{member.full_name || member.email || 'Organization member'}</option>)}</select><label htmlFor="deal-owner-reason">Reason</label><input id="deal-owner-reason" value={fields.dealOwnerReason || ''} onChange={setField('dealOwnerReason')} maxLength={500} /><button type="button" disabled={busy || !fields.dealOwner || !(fields.dealOwnerReason || '').trim()} onClick={() => perform(`/deals/${encodeURIComponent(selected.id)}/reassign`, { owner_user_id: fields.dealOwner, reason: fields.dealOwnerReason.trim() })}>Reassign owner</button></fieldset>}
          {nextOpenStage(selected) && <button type="button" disabled={busy} onClick={() => perform(`/deals/${encodeURIComponent(selected.id)}/stage`, { stage: nextOpenStage(selected) }, 'patch')}>Advance to {stageTitle(nextOpenStage(selected))}</button>}
          <label htmlFor="deal-note">Internal note</label><textarea id="deal-note" value={fields.dealNote || ''} onChange={setField('dealNote')} maxLength={4000} />
          <button type="button" disabled={busy || !(fields.dealNote || '').trim()} onClick={() => perform(`/deals/${encodeURIComponent(selected.id)}/notes`, { note: fields.dealNote.trim() })}>Add internal note</button>
          <label htmlFor="deal-activity">Activity</label><input id="deal-activity" value={fields.dealActivity || ''} onChange={setField('dealActivity')} maxLength={1000} />
          <button type="button" disabled={busy || !(fields.dealActivity || '').trim()} onClick={() => perform(`/deals/${encodeURIComponent(selected.id)}/activities`, { description: fields.dealActivity.trim() })}>Add activity</button>
          <label htmlFor="deal-lifecycle-reason">Hold, resume or closure reason</label><input id="deal-lifecycle-reason" value={fields.dealLifecycleReason || ''} onChange={setField('dealLifecycleReason')} maxLength={500} />
          <button type="button" disabled={busy || selected.status !== 'open' || !(fields.dealLifecycleReason || '').trim()} onClick={() => perform(`/deals/${encodeURIComponent(selected.id)}/hold`, { reason: fields.dealLifecycleReason.trim() })}>Put deal on hold</button>
          <button type="button" disabled={busy || selected.status !== 'on_hold' || !(fields.dealLifecycleReason || '').trim()} onClick={() => perform(`/deals/${encodeURIComponent(selected.id)}/resume`, { reason: fields.dealLifecycleReason.trim() })}>Resume deal</button>
          <label htmlFor="close-reason">Closure reason</label><input id="close-reason" value={fields.closeReason || ''} onChange={setField('closeReason')} maxLength={500} />
          <button type="button" disabled={busy || !['open', 'on_hold'].includes(String(selected.status).toLowerCase()) || !(fields.closeReason || '').trim()} onClick={() => { if (window.confirm('Close this deal as Won? This is an audited lifecycle decision.')) return perform(`/deals/${encodeURIComponent(selected.id)}/close`, { stage: 'WON', reason: fields.closeReason.trim() }); }}>Explicitly close Won</button>
          <button type="button" disabled={busy || !['open', 'on_hold'].includes(String(selected.status).toLowerCase()) || !(fields.closeReason || '').trim()} onClick={() => { if (window.confirm('Close this deal as Lost? This is an audited lifecycle decision.')) return perform(`/deals/${encodeURIComponent(selected.id)}/close`, { stage: 'LOST', reason: fields.closeReason.trim() }); }}>Explicitly close Lost</button>
          {['won', 'lost'].includes(String(selected.status).toLowerCase()) && <button type="button" disabled={busy || !(fields.dealLifecycleReason || '').trim()} onClick={() => perform(`/deals/${encodeURIComponent(selected.id)}/reopen`, { reason: fields.dealLifecycleReason.trim(), stage: 'NEW' })}>Reopen deal</button>}
        </>}
      </div>}

      {module === 'proposals' && canManage && <div className="business-module-actions">
        <h3>Proposal and negotiation actions</h3>
        <label htmlFor="proposal-deal">Deal</label><select id="proposal-deal" value={proposalDealId} onChange={setField('dealId')}><option value="">Select a deal</option>{(sections.Deals?.records || []).map((deal) => <option key={deal.id} value={deal.id}>{deal.title || deal.id}</option>)}</select>
        <button type="button" disabled={busy || !proposalDealId} onClick={refresh}>Load proposals for deal</button>
        <label htmlFor="proposal-title">Proposal title</label><input id="proposal-title" value={fields.proposalTitle || ''} onChange={setField('proposalTitle')} maxLength={200} />
        <label htmlFor="proposal-currency">Currency (ISO 4217)</label><input id="proposal-currency" value={fields.currency ?? (demoMode ? 'USD' : '')} onChange={(event) => setFields((current) => ({ ...current, currency: event.target.value.toUpperCase().replace(/[^A-Z]/g, '').slice(0, 3) }))} maxLength={3} pattern="[A-Z]{3}" autoComplete="off" />
        <button type="button" disabled={busy || !(fields.proposalTitle || '').trim() || !/^[A-Z]{3}$/.test(fields.currency ?? (demoMode ? 'USD' : '')) || !proposalDealId} onClick={() => perform(`/deals/${encodeURIComponent(proposalDealId)}/proposals`, { deal_id: proposalDealId, title: fields.proposalTitle.trim(), currency: (fields.currency ?? (demoMode ? 'USD' : '')).toUpperCase() })}>Create proposal</button>
        {selected && sections.Proposals?.records.some((item) => item.id === selected.id) && <>
          <button type="button" disabled={busy} onClick={() => loadDetail(`/proposals/${encodeURIComponent(selected.id)}`)}>Load proposal details</button>
          <button type="button" disabled={busy} onClick={() => loadDetail(`/proposals/${encodeURIComponent(selected.id)}/versions`)}>Load proposal versions</button>
          <label htmlFor="proposal-edit-title">Update title</label><input id="proposal-edit-title" value={fields.proposalEditTitle ?? selected.title ?? ''} onChange={setField('proposalEditTitle')} maxLength={200} />
          <label htmlFor="proposal-scope">Scope of work</label><textarea id="proposal-scope" value={fields.proposalScope ?? selected.scope_of_work ?? ''} onChange={setField('proposalScope')} maxLength={4000} />
          <label htmlFor="proposal-valid-until">Expiry (local time)</label><input id="proposal-valid-until" type="datetime-local" value={fields.proposalValidUntil || ''} onChange={setField('proposalValidUntil')} />
          <button type="button" disabled={busy || !String(fields.proposalEditTitle ?? selected.title ?? '').trim()} onClick={() => perform(`/proposals/${encodeURIComponent(selected.id)}`, { title: String(fields.proposalEditTitle ?? selected.title ?? '').trim(), scope_of_work: fields.proposalScope ?? selected.scope_of_work ?? null, ...(fields.proposalValidUntil ? { valid_until: new Date(fields.proposalValidUntil).toISOString() } : {}) }, 'patch')}>Save proposal details</button>
          <label htmlFor="version-reason">Version reason</label><input id="version-reason" value={fields.versionReason || ''} onChange={setField('versionReason')} maxLength={500} />
          <button type="button" disabled={busy || !(fields.versionReason || '').trim()} onClick={() => perform(`/proposals/${encodeURIComponent(selected.id)}/versions`, { revision_reason: fields.versionReason.trim() })}>Create version</button>
          <label htmlFor="price">Unit price</label><input id="price" type="number" min="0" step="0.01" value={fields.price || ''} onChange={setField('price')} />
          <label htmlFor="pricing-currency">Pricing currency (ISO 4217)</label><input id="pricing-currency" value={fields.pricingCurrency ?? (demoMode ? 'USD' : '')} onChange={(event) => setFields((current) => ({ ...current, pricingCurrency: event.target.value.toUpperCase().replace(/[^A-Z]/g, '').slice(0, 3) }))} maxLength={3} pattern="[A-Z]{3}" />
          <label htmlFor="pricing-item-name">Pricing line</label><input id="pricing-item-name" value={fields.pricingItemName ?? (demoMode ? 'Synthetic service' : '')} onChange={setField('pricingItemName')} maxLength={200} />
          <button type="button" disabled={busy || !fields.price || Number(fields.price) < 0 || !/^[A-Z]{3}$/.test(fields.pricingCurrency ?? (demoMode ? 'USD' : '')) || !(fields.pricingItemName ?? (demoMode ? 'Synthetic service' : '')).trim()} onClick={() => perform(`/proposals/${encodeURIComponent(selected.id)}/pricing`, { currency: (fields.pricingCurrency ?? (demoMode ? 'USD' : '')).toUpperCase(), line_items: [{ item_name: (fields.pricingItemName ?? (demoMode ? 'Synthetic service' : '')).trim(), quantity: '1', unit: 'unit', unit_price: fields.price, discount_percent: '0', tax_rate: '0' }] }, 'put')}>Save pricing</button>
          <button type="button" disabled={busy} onClick={() => perform(`/proposals/${encodeURIComponent(selected.id)}/pricing/submit-approval`, { comments: demoMode ? 'Local synthetic review request' : 'Pricing review requested by an authorized user.' })}>Request pricing approval</button>
          <button type="button" disabled={busy || !canReview} onClick={() => perform(`/proposals/${encodeURIComponent(selected.id)}/pricing/approve`, { comments: demoMode ? 'Reviewed in local synthetic workflow' : 'Reviewed by an authorized pricing reviewer.' })}>Approve pricing</button>
          <button type="button" disabled={busy || !canReview} onClick={() => perform(`/proposals/${encodeURIComponent(selected.id)}/pricing/reject`, { comments: 'Review required' })}>Reject pricing</button>
          <label htmlFor="negotiation-feedback">Negotiation feedback</label><textarea id="negotiation-feedback" value={fields.negotiationFeedback || ''} onChange={setField('negotiationFeedback')} maxLength={4000} />
          <button type="button" disabled={busy || !(fields.negotiationFeedback || '').trim()} onClick={() => perform(`/proposals/${encodeURIComponent(selected.id)}/negotiations`, { feedback: fields.negotiationFeedback.trim() })}>Record negotiation</button>
          <label htmlFor="negotiation-id">Negotiation ID for counteroffer</label><input id="negotiation-id" value={fields.negotiationId || ''} onChange={setField('negotiationId')} />
          <label htmlFor="counteroffer-amount">Original amount</label><input id="counteroffer-amount" type="number" min="0" step="0.01" value={fields.originalAmount || ''} onChange={setField('originalAmount')} />
          <label htmlFor="counteroffer-revised">Counteroffer amount (optional)</label><input id="counteroffer-revised" type="number" min="0" step="0.01" value={fields.counterofferAmount || ''} onChange={setField('counterofferAmount')} />
          <button type="button" disabled={busy || !fields.negotiationId || !fields.originalAmount || Number(fields.originalAmount) < 0 || !/^[A-Z]{3}$/.test(fields.pricingCurrency ?? (demoMode ? 'USD' : ''))} onClick={() => perform(`/negotiations/${encodeURIComponent(fields.negotiationId)}/counteroffers`, { original_amount: fields.originalAmount, counteroffer_amount: fields.counterofferAmount || undefined, currency: (fields.pricingCurrency ?? (demoMode ? 'USD' : '')).toUpperCase(), submitted_by_party: 'client' })}>Record counteroffer</button>
          <label htmlFor="counteroffer-id">Counteroffer ID</label><input id="counteroffer-id" value={fields.counterofferId || ''} onChange={setField('counterofferId')} />
          <button type="button" disabled={busy || !fields.counterofferId} onClick={() => { if (window.confirm('Record this counteroffer as accepted? The deal will remain open.')) return perform(`/counteroffers/${encodeURIComponent(fields.counterofferId)}/accept`, { comments: 'Accepted by authorized reviewer.' }); }}>Accept counteroffer</button>
          <button type="button" disabled={busy || !fields.counterofferId} onClick={() => perform(`/counteroffers/${encodeURIComponent(fields.counterofferId)}/reject`, { comments: 'Rejected by authorized reviewer.' })}>Reject counteroffer</button>
          <button type="button" disabled={busy} onClick={() => { if (window.confirm('Record the proposal as accepted? The deal will remain open.')) return perform(`/proposals/${encodeURIComponent(selected.id)}/accept`, { reason: 'Acceptance recorded by authorized user.' }); }}>Record proposal acceptance</button>
          <button type="button" disabled={busy} onClick={() => perform(`/proposals/${encodeURIComponent(selected.id)}/decline`, { reason: 'Declined by authorized user.' })}>Record proposal rejection</button>
          <p role="note">No proposal or negotiation is sent externally. The backend enforces self-approval and state-transition rules.</p>
        </>}
        {!canReview && <p role="note">Pricing approval remains disabled without the explicit review capability.</p>}
        {!canReview && <button type="button" disabled aria-label="Pricing approval unavailable">Pricing approval unavailable</button>}
      </div>}
    </section>
  );
}
