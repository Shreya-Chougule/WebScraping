import React from 'react';

const PROJECT_CARDS = [
  { id: 'all-projects', title: 'Discovery & All Projects', description: 'Review organization-visible discovered opportunities and filter the project list.', icon: 'projects' },
  { id: 'discovered', title: 'Private Discovery Intake', description: 'Review private listings before linking them to the shared opportunity corpus.', icon: 'inbox' },
  { id: 'qualified', title: 'Qualified Leads', description: 'Work with opportunities that passed eligibility and commercial review.', icon: 'qualified' },
  { id: 'assignments', title: 'Assignments', description: 'Review owners, collaborators, workload and assignment history.', icon: 'team' },
  { id: 'communications', title: 'Outreach & Communication', description: 'Prepare approved communications and review contact history.', icon: 'message' },
  { id: 'followups', title: 'Follow-ups & Escalations', description: 'Manage internal reminders, follow-up states and escalations.', icon: 'followup' },
  { id: 'deals', title: 'Deal Pipeline', description: 'Track deal stages, owners, holds and explicit outcomes.', icon: 'pipeline' },
  { id: 'proposals', title: 'Proposals & Negotiation', description: 'Manage proposal versions, pricing review and negotiation history.', icon: 'proposal' },
  { id: 'sources', title: 'Sources & Platforms', description: 'Inspect platform capabilities and currently available discovery methods.', icon: 'source' },
  { id: 'activity', title: 'Scraping Activity', description: 'Review recorded discovery runs and their reported results.', icon: 'activity' },
];

const SETTINGS_CARDS = [
  { id: 'account-settings', title: 'Account Management', description: 'Review your account details, role and appearance preferences.', icon: 'account' },
  { id: 'team', title: 'Team Management', description: 'Manage organization memberships and team relationships.', icon: 'team' },
  { id: 'knowledge', title: 'Company Knowledge Base', description: 'Review private documents, versions and processing status.', icon: 'knowledge' },
  { id: 'automation', title: 'Automation Settings', description: 'Configure permitted automation and manual discovery options.', icon: 'automation' },
  { id: 'scheduler', title: 'Scheduler Configuration', description: 'Inspect schedule configuration. Automatic execution remains separately gated.', icon: 'schedule' },
];

const ICONS = {
  projects: <><path d="M3 7.5 12 3l9 4.5v9L12 21l-9-4.5z"/><path d="m3.5 7.7 8.5 4.4 8.5-4.4M12 12v9"/></>,
  inbox: <><path d="M4 4h16v16H4z"/><path d="M4 13h4l2 3h4l2-3h4"/></>,
  qualified: <><circle cx="12" cy="12" r="9"/><path d="m8 12 2.5 2.5L16 9"/></>,
  team: <><circle cx="9" cy="8" r="3"/><path d="M3 20v-1a6 6 0 0 1 12 0v1zM16 5.5a3 3 0 0 1 0 5.8M18 14a5 5 0 0 1 3 4.6v1.4"/></>,
  message: <><path d="M4 5h16v12H9l-5 4z"/><path d="M8 9h8M8 13h5"/></>,
  followup: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2M17 3l3 3-3 3"/></>,
  pipeline: <><path d="M4 19V5M4 19h17"/><path d="m7 15 4-4 3 2 6-7"/></>,
  proposal: <><path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5M9 13h7M9 17h7"/></>,
  source: <><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18"/></>,
  activity: <><path d="M3 12h4l3-7 4 14 3-7h4"/></>,
  account: <><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></>,
  knowledge: <><path d="M4 5.5A3.5 3.5 0 0 1 7.5 2H20v18H7.5A3.5 3.5 0 0 0 4 23z"/><path d="M4 5.5v17M8 7h8M8 11h8"/></>,
  automation: <><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1m8.6 8.6 2.1 2.1m0-12.8-2.1 2.1m-8.6 8.6-2.1 2.1"/><circle cx="12" cy="12" r="5"/></>,
  schedule: <><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18M8 14h3M8 17h7"/></>,
};

function WorkspaceCard({ card, onNavigate, count }) {
  return (
    <button className="workspace-card" type="button" onClick={() => onNavigate(card.id)} aria-label={`Open ${card.title}`}>
      <span className="workspace-card-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">{ICONS[card.icon]}</svg></span>
      <span className="workspace-card-copy"><strong>{card.title}</strong><span>{card.description}</span>{count && <small>{count}</small>}</span>
      <span className="workspace-card-arrow" aria-hidden="true">→</span>
    </button>
  );
}

export default function WorkspaceLandingPage({ kind, onNavigate, visiblePageIds, counts = {} }) {
  const isProjects = kind === 'projects';
  const source = isProjects ? PROJECT_CARDS : SETTINGS_CARDS;
  const cards = source.filter((card) => visiblePageIds.has(card.id));
  return (
    <section className="workspace-landing" aria-label={isProjects ? 'Project Workspace' : 'Settings workspace'}>
      <div className="workspace-landing-heading">
        <div><span className="dashboard-eyebrow">{isProjects ? 'PROJECT WORKSPACE' : 'WORKSPACE SETTINGS'}</span>
          <h2>Workspace modules</h2>
          <p>{isProjects ? 'Move from discovery through qualification, ownership and deal delivery.' : 'Manage your account and organization capabilities from one place.'}</p>
        </div>
      </div>
      <div className="workspace-card-grid">
        {cards.map((card) => <WorkspaceCard key={card.id} card={card} onNavigate={onNavigate} count={counts[card.id]} />)}
      </div>
      {cards.length === 0 && <p className="muted-text">No workspace modules are available for this account.</p>}
    </section>
  );
}
