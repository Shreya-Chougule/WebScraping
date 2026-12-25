import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import BusinessModulePage from './BusinessModulePage';

function mockApi(overrides = {}) {
  return {
    get: jest.fn(async (path) => {
      if (path === '/knowledge/documents') return { documents: [{ id: 'doc-1', title: 'Synthetic guide', status: 'active' }] };
      if (path === '/knowledge/documents/doc-1/versions') return { versions: [{ id: 'version-1', approval_status: 'approved' }] };
      if (path === '/contacts') return { contacts: [{ id: 'contact-1', name: 'Synthetic Contact' }] };
      if (path === '/communications/conversations') return { conversations: [] };
      if (path === '/communications/delivery-status') return { provider_configured: false, external_dispatch_enabled: false, reviewed_admin_send_available: false, message: 'Delivery disabled for tests.' };
      if (path === '/templates') return { templates: [] };
      if (path === '/follow-ups') return { follow_ups: [] };
      if (path === '/escalations') return { escalations: [] };
      if (path === '/follow-ups/reminders') return { reminders: [] };
      if (path === '/deals') return { deals: [] };
      if (path === '/deals/deal-1/proposals') return { proposals: [{ id: 'proposal-1', title: 'Synthetic proposal', status: 'DRAFT' }] };
      return {};
    }),
    post: jest.fn(async () => ({})),
    patch: jest.fn(async () => ({})),
    put: jest.fn(async () => ({})),
    ...overrides,
  };
}

test('Knowledge Base screen loads actual document list and version endpoint', async () => {
  const api = mockApi();
  render(<BusinessModulePage module="knowledge" api={api} currentUser={{ role: 'admin' }} demoMode />);
  expect(await screen.findByRole('button', { name: /Synthetic guide/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Load document versions' }));
  await waitFor(() => expect(api.get).toHaveBeenCalledWith('/knowledge/documents/doc-1/versions'));
  expect(await screen.findByText(/Loaded 1 document version/)).toBeInTheDocument();
  expect(screen.getByText(/Demo documents are read-only/i)).toBeInTheDocument();
});

test('assistant source link opens the authorized document and requested version context', async () => {
  const priorPath = `${window.location.pathname}${window.location.search}`;
  window.history.pushState({}, '', '/settings/knowledge?documentId=doc-1&versionId=version-1');
  const api = mockApi({
    get: jest.fn(async (path) => {
      if (path === '/knowledge/documents') return { documents: [{ id: 'doc-1', title: 'Synthetic guide', status: 'active' }] };
      if (path === '/knowledge/documents/doc-1') return { document: { id: 'doc-1', title: 'Synthetic guide' } };
      if (path === '/knowledge/documents/doc-1/versions') return { versions: [{ id: 'version-1', version_number: 1, approval_status: 'approved' }] };
      return {};
    }),
  });
  render(<BusinessModulePage module="knowledge" api={api} currentUser={{ role: 'employee' }} demoMode={false} />);
  await waitFor(() => expect(api.get).toHaveBeenCalledWith('/knowledge/documents/doc-1'));
  expect(await screen.findByText(/Opened the source document and its available version history/)).toBeInTheDocument();
  expect(screen.getAllByText('View details').length).toBeGreaterThan(0);
  expect(screen.queryByText(/"selected_version"/)).not.toBeInTheDocument();
  window.history.pushState({}, '', priorPath || '/');
});

test('demo deal pipeline loads its organization-scoped synthetic owner directory', async () => {
  const api = mockApi({
    get: jest.fn(async (path) => {
      if (path === '/deals') return { deals: [] };
      if (path === '/contacts') return { contacts: [] };
      if (path === '/projects/search?qualifying_status=approved&limit=100') return [];
      if (path === '/deals/pipeline/stages') return { stages: [], open_stage_order: [] };
      if (path === '/demo/users') return [{ id: 'demo-employee', full_name: 'Demo Employee' }];
      return {};
    }),
  });
  render(<BusinessModulePage module="deals" api={api} currentUser={{ role: 'admin' }} demoMode />);
  await waitFor(() => expect(api.get).toHaveBeenCalledWith('/demo/users'));
  expect(api.get).not.toHaveBeenCalledWith('/users');
});

test('unavailable backend stays unavailable without substituting demo success', async () => {
  const api = mockApi({ get: jest.fn().mockRejectedValue(new Error('503 unavailable')) });
  render(<BusinessModulePage module="deals" api={api} currentUser={{ role: 'admin' }} demoMode={false} />);
  expect(await screen.findByText(/Deals: 503 unavailable/)).toBeInTheDocument();
  expect(screen.queryByText(/Synthetic deal/)).not.toBeInTheDocument();
});

test('pricing controls remain disabled without an explicit capability', async () => {
  const api = mockApi({ get: jest.fn(async () => ({ deals: [{ id: 'deal-1', title: 'Deal 1' }] })) });
  render(<BusinessModulePage module="proposals" api={api} currentUser={{ role: 'admin' }} demoMode />);
  await screen.findByRole('button', { name: 'Deal 1' });
  expect(screen.getByRole('button', { name: 'Pricing approval unavailable' })).toBeDisabled();
  expect(screen.getByText(/Pricing approval remains disabled without the explicit review capability/i)).toBeInTheDocument();
});

test('deal creation uses the verified request shape and refreshes data', async () => {
  const api = mockApi();
  render(<BusinessModulePage module="deals" api={api} currentUser={{ role: 'admin' }} demoMode />);
  fireEvent.change(await screen.findByLabelText('Deal title'), { target: { value: 'Synthetic deal' } });
  fireEvent.change(screen.getByLabelText('Contact ID'), { target: { value: 'contact-1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Create deal' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/deals', {
    project_id: 'demo-opportunity-1', contact_id: 'contact-1', title: 'Synthetic deal',
  }));
  expect(api.get).toHaveBeenCalledWith('/deals');
  expect(await screen.findByText(/The backend accepted the operation/)).toBeInTheDocument();
});

test('proposal pricing uses the backend PUT contract and decimal form value', async () => {
  const api = mockApi({
    get: jest.fn(async (path) => {
      if (path === '/deals') return { deals: [{ id: 'deal-1', title: 'Synthetic deal' }] };
      if (path === '/deals/deal-1/proposals') return { proposals: [{ id: 'proposal-1', title: 'Synthetic proposal', status: 'DRAFT' }] };
      return {};
    }),
  });
  render(<BusinessModulePage module="proposals" api={api} currentUser={{ role: 'admin', capabilities: [] }} demoMode />);
  fireEvent.click(await screen.findByRole('button', { name: /Synthetic proposal/ }));
  fireEvent.change(screen.getByLabelText('Unit price'), { target: { value: '125.50' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save pricing' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/proposals/proposal-1/pricing', {
    currency: 'USD', line_items: [{ item_name: 'Synthetic service', quantity: '1', unit: 'unit', unit_price: '125.50', discount_percent: '0', tax_rate: '0' }],
  }));
  expect(await screen.findByText(/The backend accepted the operation/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Approve pricing' })).toBeDisabled();
});

test('a pending mutation cannot be submitted twice', async () => {
  let release;
  const api = mockApi({ post: jest.fn(() => new Promise((resolve) => { release = resolve; })) });
  render(<BusinessModulePage module="deals" api={api} currentUser={{ role: 'admin' }} demoMode />);
  fireEvent.change(await screen.findByLabelText('Deal title'), { target: { value: 'Single submit' } });
  fireEvent.change(screen.getByLabelText('Contact ID'), { target: { value: 'contact-1' } });
  const button = screen.getByRole('button', { name: 'Create deal' });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(api.post).toHaveBeenCalledTimes(1);
  release({ id: 'deal-new', title: 'Single submit' });
  expect(await screen.findByText(/The backend accepted the operation/)).toBeInTheDocument();
});

test('contact validation blocks empty creation and shows an API authorization error', async () => {
  const api = mockApi({
    get: jest.fn(async (path) => path === '/contacts' ? { contacts: [] } : path === '/communications/conversations' ? { conversations: [] } : { templates: [] }),
    post: jest.fn().mockRejectedValue(new Error('Permission denied for this organization.')),
  });
  render(<BusinessModulePage module="communications" api={api} currentUser={{ role: 'employee' }} demoMode />);
  const create = await screen.findByRole('button', { name: 'Create contact' });
  expect(create).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Contact name'), { target: { value: 'Synthetic contact' } });
  expect(create).toBeEnabled();
  fireEvent.click(create);
  expect(await screen.findByText('Permission denied for this organization.')).toBeInTheDocument();
  expect(api.post).toHaveBeenCalledWith('/contacts', { project_id: 'demo-opportunity-1', name: 'Synthetic contact', email: undefined });
});

test('communications saves a selected email template as a draft without dispatching it', async () => {
  const api = mockApi({
    get: jest.fn(async (path) => {
      if (path === '/contacts') return { contacts: [{ id: 'contact-1', project_id: 'project-1', name: 'Synthetic Client', email: 'client@example.test', is_verified: true, opted_out: false }] };
      if (path === '/communications/conversations') return { conversations: [] };
      if (path === '/templates') return { templates: [{ id: 'template-1', name: 'Introduction', template_type: 'introduction', channel: 'email', is_active: true, version: 2 }] };
      if (path === '/communications/delivery-status') return { provider_configured: false, external_dispatch_enabled: false, reviewed_admin_send_available: false, message: 'Delivery disabled for tests.' };
      if (path === '/projects/search?qualifying_status=approved&limit=100') return [{ id: 'project-1', title: 'Synthetic opportunity' }];
      return {};
    }),
    post: jest.fn(async (path) => path.startsWith('/communications/outreach/') ? {
      conversation: { id: 'conversation-1', channel: 'email' },
      message: { id: 'draft-1', direction: 'outbound', channel: 'email', delivery_status: 'manual_pending', subject: 'Reviewed subject', body: 'Reviewed draft', sent_at: null },
    } : {}),
  });
  render(<BusinessModulePage module="communications" api={api} currentUser={{ id: 'admin-1', role: 'admin' }} demoMode={false} />);
  const project = await screen.findByLabelText('Approved organization opportunity');
  await screen.findByRole('option', { name: 'Synthetic opportunity' });
  fireEvent.change(project, { target: { value: 'project-1' } });
  await waitFor(() => expect(project).toHaveValue('project-1'));
  const contact = await screen.findByLabelText('Authorized project contact');
  fireEvent.change(contact, { target: { value: 'contact-1' } });
  await waitFor(() => expect(contact).toHaveValue('contact-1'));
  fireEvent.change(screen.getByLabelText('Email template'), { target: { value: 'template-1' } });
  fireEvent.change(screen.getByLabelText('Email subject'), { target: { value: 'Synthetic subject' } });
  fireEvent.change(screen.getByLabelText('Email draft body'), { target: { value: 'Synthetic draft content' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save email draft for review' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/communications/outreach/project-1', expect.objectContaining({
    contact_id: 'contact-1', channel: 'email', template_id: 'template-1', subject: 'Synthetic subject',
    body: 'Synthetic draft content', draft_only: true, mark_manual_sent: false,
  })));
  expect(await screen.findByText('Email draft saved. No message was sent.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Send reviewed email' })).toBeDisabled();
  expect(api.post.mock.calls.some(([path]) => path.includes('/dispatch'))).toBe(false);
});

test('Admin dispatch requires enabled readiness and an explicit UI confirmation', async () => {
  const confirm = jest.spyOn(window, 'confirm').mockReturnValue(true);
  const api = mockApi({
    get: jest.fn(async (path) => {
      if (path === '/contacts') return { contacts: [{ id: 'contact-1', project_id: 'project-1', name: 'Synthetic Client', email: 'client@example.test', is_verified: true, opted_out: false }] };
      if (path === '/communications/conversations') return { conversations: [] };
      if (path === '/templates') return { templates: [] };
      if (path === '/communications/delivery-status') return { provider_configured: true, external_dispatch_enabled: true, email_channel_permitted: true, reviewed_admin_send_available: true, message: 'Admin review sending is enabled.' };
      if (path === '/projects/search?qualifying_status=approved&limit=100') return [{ id: 'project-1', title: 'Synthetic opportunity' }];
      return {};
    }),
    post: jest.fn(async (path) => path.includes('/dispatch') ? { message: { delivery_status: 'sent' } } : {
      conversation: { id: 'conversation-1', channel: 'email' },
      message: { id: 'draft-2', direction: 'outbound', channel: 'email', delivery_status: 'manual_pending', subject: 'Synthetic subject', body: 'Reviewed draft', sent_at: null },
    }),
  });
  render(<BusinessModulePage module="communications" api={api} currentUser={{ id: 'admin-1', role: 'admin' }} demoMode={false} />);
  const project = await screen.findByLabelText('Approved organization opportunity');
  await screen.findByRole('option', { name: 'Synthetic opportunity' });
  fireEvent.change(project, { target: { value: 'project-1' } });
  await waitFor(() => expect(project).toHaveValue('project-1'));
  const contact = await screen.findByLabelText('Authorized project contact');
  fireEvent.change(contact, { target: { value: 'contact-1' } });
  await waitFor(() => expect(contact).toHaveValue('contact-1'));
  fireEvent.change(screen.getByLabelText('Email draft body'), { target: { value: 'Reviewed draft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save email draft for review' }));
  const send = await screen.findByRole('button', { name: 'Send reviewed email' });
  expect(send).toBeEnabled();
  fireEvent.click(send);
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/communications/conversations/conversation-1/drafts/draft-2/dispatch', {
    confirmed: true, idempotency_key: 'reviewed-email-draft-2',
  }));
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining('client@example.test'));
  expect(await screen.findByText('The provider accepted the email; inbox delivery is not confirmed.')).toBeInTheDocument();
  confirm.mockRestore();
});

test('production proposal creation requires an explicit currency and uses the deal path identifier', async () => {
  const api = mockApi({
    get: jest.fn(async (path) => {
      if (path === '/deals') return { deals: [{ id: 'deal-hosted', title: 'Authorized deal' }] };
      if (path === '/deals/deal-hosted/proposals') return { proposals: [] };
      return {};
    }),
  });
  render(<BusinessModulePage module="proposals" api={api} currentUser={{ role: 'admin' }} demoMode={false} />);
  const dealSelect = await screen.findByLabelText('Deal');
  await screen.findByRole('option', { name: 'Authorized deal' });
  fireEvent.change(dealSelect, { target: { value: 'deal-hosted' } });
  await waitFor(() => expect(dealSelect).toHaveValue('deal-hosted'));
  fireEvent.change(screen.getByLabelText('Proposal title'), { target: { value: 'Scoped proposal' } });
  const create = screen.getByRole('button', { name: 'Create proposal' });
  expect(create).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Currency (ISO 4217)'), { target: { value: 'INR' } });
  fireEvent.click(create);
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/deals/deal-hosted/proposals', {
    deal_id: 'deal-hosted', title: 'Scoped proposal', currency: 'INR',
  }));
  expect(await screen.findByText(/The backend accepted the operation/)).toBeInTheDocument();
});

test('production deal reassignment uses the organization member directory and audited endpoint', async () => {
  const api = mockApi({
    get: jest.fn(async (path) => {
      if (path === '/deals') return { deals: [{ id: 'deal-1', title: 'Scoped deal', stage: 'NEW', status: 'open' }] };
      if (path === '/users') return [{ id: 'member-2', full_name: 'Team Member', is_active: true }];
      if (path === '/deals/pipeline/stages') return {
        stages: [{ stage: 'NEW', category: 'open' }],
        open_stage_order: ['NEW'],
      };
      return {};
    }),
  });
  render(<BusinessModulePage module="deals" api={api} currentUser={{ role: 'admin' }} demoMode={false} />);
  fireEvent.click(await screen.findByRole('button', { name: /Scoped deal/ }));
  fireEvent.change(screen.getByLabelText('Organization member'), { target: { value: 'member-2' } });
  fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'Capacity balancing' } });
  fireEvent.click(screen.getByRole('button', { name: 'Reassign owner' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/deals/deal-1/reassign', {
    owner_user_id: 'member-2', reason: 'Capacity balancing',
  }));
  expect(await screen.findByText(/The backend accepted the operation/)).toBeInTheDocument();
});

test('production follow-ups load tenant contacts and create only a manual record', async () => {
  const api = mockApi({
    get: jest.fn(async (path) => {
      if (path === '/contacts') return { contacts: [{ id: 'contact-1', name: 'Authorized Contact', project_id: 'project-1' }] };
      if (path === '/projects/search?qualifying_status=approved&limit=100') return [{ id: 'project-1', title: 'Approved project' }];
      return {};
    }),
  });
  render(<BusinessModulePage module="followups" api={api} currentUser={{ role: 'employee' }} demoMode={false} />);
  const projectSelect = await screen.findByLabelText('Approved organization opportunity');
  await screen.findByRole('option', { name: 'Approved project' });
  fireEvent.change(projectSelect, { target: { value: 'project-1' } });
  await waitFor(() => expect(projectSelect).toHaveValue('project-1'));
  const contactSelect = screen.getByLabelText('Contact');
  await screen.findByRole('option', { name: 'Authorized Contact' });
  fireEvent.change(contactSelect, { target: { value: 'contact-1' } });
  await waitFor(() => expect(contactSelect).toHaveValue('contact-1'));
  fireEvent.change(screen.getByLabelText('Follow-up note'), { target: { value: 'Prepare internal follow-up' } });
  const create = screen.getByRole('button', { name: 'Create manual follow-up' });
  expect(create).toBeEnabled();
  fireEvent.click(create);
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/follow-ups', expect.objectContaining({
    project_id: 'project-1', contact_id: 'contact-1', mode: 'manual', interval_hours: 72,
  })));
  expect(await screen.findByText(/The backend accepted the operation/)).toBeInTheDocument();
});
