import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import './App.css';
import { createApiClient } from './services/apiClient';
import { StatusBanner } from './components/FeedbackStates';
import TeamPage from './pages/TeamPage';
import AutomationSettingsPage from './pages/AutomationSettingsPage';
import NotificationsPage from './pages/NotificationsPage';
import QualifiedLeadsPage from './pages/QualifiedLeadsPage';
import AssignmentsPage from './pages/AssignmentsPage';
import ProjectDetailModal from './components/ProjectDetailModal';
import { DashboardDistributions } from './components/DashboardDistributions';
import KeyboardScrollableTable from './components/KeyboardScrollableTable';
import AIAssistantPage from './pages/AIAssistantPage';
import ChatbotWidget from './components/ChatbotWidget';
import {
  expectArrayResponse,
  expectDashboardAnalytics,
  expectDailyOpportunitiesResponse,
  expectNotificationList,
  expectSchedulerStatus,
} from './services/responseValidation';

const PAGE_SIZE = 50;
const SCRAPING_RUNS_PAGE_SIZE = 50;
const THEME_STORAGE_KEY = 'scrapescout_theme';

const NAV_ITEMS = [
  { id: 'dashboard', label: 'Dashboard', icon: '📊' },
  { id: 'assistant', label: 'AI Assistant', icon: '✦' },
  { id: 'projects', label: 'Projects', icon: '💼' },
  { id: 'qualified', label: 'Qualified Leads', icon: '🎯' },
  { id: 'assignments', label: 'Assignments', icon: '📌' },
  { id: 'sources', label: 'Sources', icon: '🔌' },
  { id: 'scheduler', label: 'Scheduler', icon: '⏰' },
  { id: 'activity', label: 'Scraping Activity', icon: '📋' },
  { id: 'exports', label: 'Exports', icon: '📥' },
  { id: 'notifications', label: 'Notifications', icon: '🔔' },
  { id: 'team', label: 'Team', icon: '👥' },
  { id: 'automation', label: 'Automation', icon: '🤖' },
  { id: 'settings', label: 'Settings', icon: '⚙️' },
];

const WEEKDAY_LABELS = [
  { value: 0, label: 'Mon' },
  { value: 1, label: 'Tue' },
  { value: 2, label: 'Wed' },
  { value: 3, label: 'Thu' },
  { value: 4, label: 'Fri' },
  { value: 5, label: 'Sat' },
  { value: 6, label: 'Sun' },
];

const PLANNED_SOURCES = [
  {
    name: 'Guru',
    url: 'https://www.guru.com',
    description: 'Freelance marketplace integration planned for future parser support.',
  },
  {
    name: 'PeoplePerHour',
    url: 'https://www.peopleperhour.com',
    description: 'Hourly and fixed-price freelance project feed planned.',
  },
  {
    name: 'Freelancer.com',
    url: 'https://www.freelancer.com',
    description: 'Global freelance contest and project API integration planned.',
  },
  {
    name: 'Malt',
    url: 'https://www.malt.com',
    description: 'European freelance opportunity discovery planned.',
  },
];

const PAGE_META = {
  assistant: {
    title: 'AI Assistant',
    subtitle: 'Explore the ScrapeScout assistant interface. Replies are local demo content and do not use live project data.',
  },
  dashboard: {
    title: 'Dashboard Overview',
    subtitle: 'Monitor freelance lead discovery, source health, and manual Truelancer runs.',
  },
  projects: {
    title: 'Discovered Projects',
    subtitle: 'Search, filter, inspect, and manage collected freelance opportunities.',
  },
  qualified: {
    title: 'Qualified Leads',
    subtitle: 'Compare backend keyword confidence against mock commercial fit explanations.',
  },
  assignments: {
    title: 'Team Assignments & Availability',
    subtitle: 'Preview team availability and project ownership (Demo / Mock Data — Pending Backend API).',
  },
  sources: {
    title: 'Data Sources',
    subtitle: 'Manage active scraping integrations and view planned platforms.',
  },
  scheduler: {
    title: 'Recurring Scheduler',
    subtitle: 'Configure daily, weekly, monthly, and custom automated scraping schedules.',
  },
  activity: {
    title: 'Scraping Activity',
    subtitle: 'Inspect execution history, record counts, and run diagnostics.',
  },
  exports: {
    title: 'Exports',
    subtitle: 'Download filtered freelance project opportunities in CSV or Excel format.',
  },
  notifications: {
    title: 'Notifications Center',
    subtitle: 'Review user-specific alerts, system broadcasts, and read receipts.',
  },
  team: {
    title: 'Team Management',
    subtitle: 'View registered ScrapeScout accounts and role permissions (Admin only).',
  },
  automation: {
    title: 'Automation Settings',
    subtitle: 'Manage scraping sources, classification keywords, and manual fetch options.',
  },
  settings: {
    title: 'Settings',
    subtitle: 'Manage your workspace appearance, account profile, and regional defaults.',
  },
};

function App() {
  // Theme State (persisted in localStorage)
  const [theme, setTheme] = useState(() => {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    return saved === 'light' || saved === 'dark' ? saved : 'dark';
  });

  // Navigation State
  const [activePage, setActivePage] = useState('dashboard');
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const mobileMenuButtonRef = useRef(null);
  const sidebarRef = useRef(null);
  const mainWorkspaceRef = useRef(null);
  const firstSidebarItemRef = useRef(null);
  const sidebarCloseFocusTargetRef = useRef(null);
  const notificationButtonRef = useRef(null);

  // Authentication State
  const [token, setToken] = useState(() => localStorage.getItem('scrapescout_token') || '');
  const [currentUser, setCurrentUser] = useState(() => {
    const cached = localStorage.getItem('scrapescout_user');
    try {
      return cached ? JSON.parse(cached) : null;
    } catch {
      return null;
    }
  });
  const [authMode, setAuthMode] = useState('login'); // 'login' | 'register'
  const [authEmail, setAuthEmail] = useState('');
  const [authPassword, setAuthPassword] = useState('');
  const [authFullName, setAuthFullName] = useState('');
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState('');

  // Notifications State
  const [showNotifications, setShowNotifications] = useState(false);
  const [notifications, setNotifications] = useState([]);
  const [unreadNotifsCount, setUnreadNotifsCount] = useState(0);
  const [notifsLoading, setNotifsLoading] = useState(false);
  const [notifsError, setNotifsError] = useState('');

  // Projects, Sources, Runs & Analytics State
  const [projects, setProjects] = useState([]);
  const [projectsError, setProjectsError] = useState('');
  const [allProjects, setAllProjects] = useState([]);
  const [allProjectsStatus, setAllProjectsStatus] = useState('not_loaded');
  const [allProjectsError, setAllProjectsError] = useState('');
  const [selectedProject, setSelectedProject] = useState(null);
  const [sources, setSources] = useState([]);
  const [sourcesLoading, setSourcesLoading] = useState(false);
  const [sourcesError, setSourcesError] = useState('');
  const [scrapingRuns, setScrapingRuns] = useState([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [runsError, setRunsError] = useState('');
  const [runsOffset, setRunsOffset] = useState(0);
  const [hasMoreRuns, setHasMoreRuns] = useState(false);
  const [analytics, setAnalytics] = useState(null);
  const [analyticsError, setAnalyticsError] = useState('');

  // Recurring Scheduler State
  const [schedules, setSchedules] = useState([]);
  const [schedulesLoading, setSchedulesLoading] = useState(false);
  const [schedulesUnavailable, setSchedulesUnavailable] = useState(false);
  const [schedulerStatus, setSchedulerStatus] = useState({ scheduler_enabled: false, running: false });
  const [schedulerStatusLoading, setSchedulerStatusLoading] = useState(false);
  const [schedulerStatusError, setSchedulerStatusError] = useState('');
  const [scheduleError, setScheduleError] = useState('');
  const [savingSchedule, setSavingSchedule] = useState(false);
  const [editingScheduleId, setEditingScheduleId] = useState(null);
  const [schedSourceId, setSchedSourceId] = useState('');
  const [schedName, setSchedName] = useState('Truelancer Recurring Sync');
  const [schedFrequency, setSchedFrequency] = useState('daily');
  const [schedTimeOfDay, setSchedTimeOfDay] = useState('09:00');
  const [schedWeekdays, setSchedWeekdays] = useState([0, 2, 4]);
  const [schedDayOfMonth, setSchedDayOfMonth] = useState(1);
  const [schedCustomType, setSchedCustomType] = useState('cron'); // 'cron' | 'interval'
  const [schedCronExpr, setSchedCronExpr] = useState('0 */6 * * *');
  const [schedIntervalMinutes, setSchedIntervalMinutes] = useState(60);
  const [schedTimezone, setSchedTimezone] = useState('Asia/Kolkata');
  const [schedMaxPages, setSchedMaxPages] = useState(3);
  const [schedMinInterval, setSchedMinInterval] = useState(1.0);
  const [schedEnabled, setSchedEnabled] = useState(true);

  // Manual Truelancer Fetch State
  const [fetchingTruelancer, setFetchingTruelancer] = useState(false);
  const [lastFetchResult, setLastFetchResult] = useState(null);
  const [fetchError, setFetchError] = useState('');

  // Search & Filters State
  const [searchTerm, setSearchTerm] = useState('');
  const [selectedType, setSelectedType] = useState('All');
  const [selectedCategory, setSelectedCategory] = useState('All');
  const [selectedTechnology, setSelectedTechnology] = useState('All');
  const [selectedLocation, setSelectedLocation] = useState('');
  const [selectedSourceId, setSelectedSourceId] = useState('All');
  const [postedFrom, setPostedFrom] = useState('');
  const [postedTo, setPostedTo] = useState('');
  const [offset, setOffset] = useState(0);
  const [hasMore, setHasMore] = useState(false);

  // UI Feedback States
  const [loading, setLoading] = useState(false);
  const [analyticsLoading, setAnalyticsLoading] = useState(false);
  const [exportingFormat, setExportingFormat] = useState(null); // 'csv' | 'excel' | null
  const [addingProject, setAddingProject] = useState(false);
  const [error, setError] = useState('');
  const [successMessage, setSuccessMessage] = useState('');

  // New Project Form Inputs
  const [newTitle, setNewTitle] = useState('');
  const [newUrl, setNewUrl] = useState('');
  const [newDescription, setNewDescription] = useState('');

  // Daily Opportunities State
  const [dailyDate, setDailyDate] = useState(() => {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Kolkata',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(new Date());
  });
  const [dailyData, setDailyData] = useState(null);
  const [dailyLoading, setDailyLoading] = useState(false);
  const [dailyError, setDailyError] = useState('');
  const [showAllDailyProjects, setShowAllDailyProjects] = useState(false);
  const dailyDateRef = useRef(dailyDate);
  dailyDateRef.current = dailyDate;
  const projectsRequestRef = useRef(null);
  const projectsRequestSequenceRef = useRef(0);
  const lastProjectRequestKeyRef = useRef(null);
  const dailyRequestRef = useRef(null);
  const dailyRequestSequenceRef = useRef(0);
  const sourcesRequestRef = useRef(null);
  const scrapingRunsRequestRef = useRef(null);
  const analyticsRequestRef = useRef(null);

  useEffect(() => {
    const workspace = mainWorkspaceRef.current;
    if (!mobileNavOpen) {
      if (workspace) workspace.inert = false;
      const focusTarget = sidebarCloseFocusTargetRef.current;
      sidebarCloseFocusTargetRef.current = null;
      focusTarget?.focus();
      return undefined;
    }

    if (workspace) workspace.inert = true;
    firstSidebarItemRef.current?.focus();

    const focusableItems = () => Array.from(sidebarRef.current?.querySelectorAll(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    ) || []).filter((element) => {
      const style = window.getComputedStyle(element);
      return element.tabIndex >= 0 && style.display !== 'none' && style.visibility !== 'hidden';
    });

    const handleEscape = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        sidebarCloseFocusTargetRef.current = mobileMenuButtonRef.current;
        setMobileNavOpen(false);
      } else if (event.key === 'Tab') {
        const items = focusableItems();
        if (!items.length) {
          event.preventDefault();
          firstSidebarItemRef.current?.focus();
          return;
        }
        const first = items[0];
        const last = items[items.length - 1];
        if (!sidebarRef.current?.contains(document.activeElement)) {
          event.preventDefault();
          first.focus();
        } else if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    const handleFocusIn = (event) => {
      if (!sidebarRef.current?.contains(event.target)) {
        (firstSidebarItemRef.current || focusableItems()[0])?.focus();
      }
    };
    const handleViewportResize = () => {
      if (window.innerWidth > 860) {
        sidebarCloseFocusTargetRef.current = document.getElementById('active-page-heading');
        setMobileNavOpen(false);
      }
    };
    document.addEventListener('keydown', handleEscape);
    document.addEventListener('focusin', handleFocusIn);
    window.addEventListener('resize', handleViewportResize);
    return () => {
      document.removeEventListener('keydown', handleEscape);
      document.removeEventListener('focusin', handleFocusIn);
      window.removeEventListener('resize', handleViewportResize);
      if (workspace) workspace.inert = false;
    };
  }, [mobileNavOpen]);

  useEffect(() => {
    if (!showNotifications) return undefined;
    const handleEscape = (event) => {
      if (event.key === 'Escape') {
        setShowNotifications(false);
        notificationButtonRef.current?.focus();
      }
    };
    document.addEventListener('keydown', handleEscape);
    return () => document.removeEventListener('keydown', handleEscape);
  }, [showNotifications]);

  const isLoggedIn = Boolean(token && currentUser);
  const isAdmin = currentUser?.role === 'admin';

  // Persist theme preference and apply data-theme attribute
  useEffect(() => {
    localStorage.setItem(THEME_STORAGE_KEY, theme);
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);

  const toggleTheme = () => {
    setTheme((prev) => (prev === 'dark' ? 'light' : 'dark'));
  };

  const clearSession = useCallback((authMessage = '') => {
    setToken('');
    setCurrentUser(null);
    localStorage.removeItem('scrapescout_token');
    localStorage.removeItem('scrapescout_user');
    setProjects([]);
    setProjectsError('');
    setAllProjects([]);
    setAllProjectsStatus('not_loaded');
    setAllProjectsError('');
    setSelectedProject(null);
    setSources([]);
    setSourcesError('');
    setSourcesLoading(false);
    setScrapingRuns([]);
    setRunsError('');
    setRunsLoading(false);
    setRunsOffset(0);
    setHasMoreRuns(false);
    setSchedules([]);
    setSchedulesLoading(false);
    setSchedulesUnavailable(false);
    setScheduleError('');
    setSchedulerStatus({ scheduler_enabled: false, running: false, default_timezone: 'Asia/Kolkata' });
    setSchedulerStatusLoading(false);
    setSchedulerStatusError('');
    setAnalytics(null);
    setAnalyticsError('');
    setAnalyticsLoading(false);
    setDailyData(null);
    setNotifications([]);
    setUnreadNotifsCount(0);
    setNotifsError('');
    setLastFetchResult(null);
    setFetchError('');
    setError('');
    setSuccessMessage('');
    if (authMessage) {
      setAuthError(authMessage);
    }
  }, []);

  const api = useMemo(
    () =>
      createApiClient({
        getToken: () => token,
        onUnauthorized: () => {
          clearSession('Your session has expired. Please sign in again.');
        },
      }),
    [token, clearSession]
  );

  const formatField = (value) => {
    if (value === null || value === undefined || value === '') {
      return 'Not specified';
    }
    if (Array.isArray(value)) {
      return value.length
        ? value.map((item) =>
            typeof item === 'object' && item !== null ? JSON.stringify(item) : String(item)
          ).join(', ')
        : 'Not specified';
    }
    if (typeof value === 'object') {
      return JSON.stringify(value);
    }
    return String(value);
  };

  const formatTimestamp = (value) => {
    if (!value) return '—';
    const dt = new Date(value);
    if (Number.isNaN(dt.getTime())) return String(value);
    return dt.toLocaleString();
  };

  // Build query parameters for search and export
  const buildProjectQueryParams = useCallback((currentOffset = 0, isExport = false) => {
    const params = new URLSearchParams();

    const search = searchTerm.trim();
    if (search) params.set('search', search);
    if (selectedType !== 'All') params.set('project_type', selectedType);
    if (selectedCategory !== 'All') params.set('category', selectedCategory);
    if (selectedTechnology !== 'All') params.set('technology', selectedTechnology);
    if (selectedLocation.trim()) params.set('location', selectedLocation.trim());
    if (selectedSourceId !== 'All') params.set('source_id', selectedSourceId);
    if (postedFrom) params.set('posted_from', `${postedFrom}T00:00:00`);
    if (postedTo) params.set('posted_to', `${postedTo}T23:59:59`);

    if (!isExport) {
      params.set('limit', String(PAGE_SIZE));
      params.set('offset', String(currentOffset));
    }

    return params;
  }, [
    searchTerm,
    selectedType,
    selectedCategory,
    selectedTechnology,
    selectedLocation,
    selectedSourceId,
    postedFrom,
    postedTo,
  ]);

  // Fetch projects from backend
  const fetchProjects = useCallback((currentOffset = 0, append = false) => {
    const query = buildProjectQueryParams(currentOffset, false).toString();
    const requestKey = `${query}|append:${append}`;
    if (projectsRequestRef.current?.key === requestKey) {
      return projectsRequestRef.current.promise;
    }
    const requestSequence = ++projectsRequestSequenceRef.current;
    lastProjectRequestKeyRef.current = requestKey;
    setLoading(true);
    setProjectsError('');
    setError('');

    const request = (async () => {
      try {
        const data = await api.get(`/projects/search?${query}`);
        if (!Array.isArray(data)) {
          throw new Error('Unexpected response from /projects/search: expected an array.');
        }
        const rows = data;

        if (requestSequence === projectsRequestSequenceRef.current) {
          setProjects((previous) => (append ? [...previous, ...rows] : rows));
          setOffset(currentOffset);
          setHasMore(rows.length === PAGE_SIZE);
        }
      } catch (err) {
        console.error('Error fetching projects:', err);
        const message = err.message || 'Unable to load projects.';
        if (requestSequence === projectsRequestSequenceRef.current) setProjectsError(message);
      } finally {
        if (projectsRequestRef.current?.promise === request) {
          projectsRequestRef.current = null;
          setLoading(false);
        }
      }
    })();
    projectsRequestRef.current = { key: requestKey, promise: request };
    return request;
  }, [buildProjectQueryParams, api]);

  // Fetch all projects for metadata options
  const fetchAllProjects = useCallback(async () => {
    setAllProjectsStatus('loading');
    setAllProjectsError('');
    try {
      const data = await api.get('/projects');
      if (!Array.isArray(data)) {
        throw new Error('Unexpected response from /projects: expected an array.');
      }
      setAllProjects(data);
      setAllProjectsStatus('success');
    } catch (err) {
      console.error('Error fetching all projects:', err);
      setAllProjectsError(err.message || 'Unable to load project distribution data.');
      setAllProjectsStatus('error');
      if (err?.isPermissionError) {
        setError(err.message);
      }
    }
  }, [api]);

  // Fetch active sources list
  const fetchSources = useCallback(() => {
    if (sourcesRequestRef.current) return sourcesRequestRef.current;
    setSourcesLoading(true);
    setSourcesError('');
    const request = (async () => {
      try {
        const data = await api.get('/sources?is_active=true');
        const activeOnly = expectArrayResponse(data, '/sources?is_active=true').filter(
          (src) => src && src.is_active !== false
        );
        setSources(activeOnly);
      } catch (err) {
        console.error('Error fetching sources:', err);
        setSourcesError(err.message || 'Unable to load active sources.');
      } finally {
        setSourcesLoading(false);
        sourcesRequestRef.current = null;
      }
    })();
    sourcesRequestRef.current = request;
    return request;
  }, [api]);

  // Fetch scraping run history
  const fetchScrapingRuns = useCallback((currentOffset = 0, append = false) => {
    if (scrapingRunsRequestRef.current) return scrapingRunsRequestRef.current;
    setRunsLoading(true);
    setRunsError('');
    const request = (async () => {
      try {
        const params = new URLSearchParams({
          limit: String(SCRAPING_RUNS_PAGE_SIZE),
          offset: String(currentOffset),
        });
        const data = expectArrayResponse(
          await api.get(`/scraping-runs?${params.toString()}`),
          '/scraping-runs',
        );
        setScrapingRuns((previous) => (append ? [...previous, ...data] : data));
        setRunsOffset(currentOffset);
        setHasMoreRuns(data.length === SCRAPING_RUNS_PAGE_SIZE);
      } catch (err) {
        console.error('Error fetching scraping runs:', err);
        setRunsError(err.message || 'Unable to load scraping run history.');
      } finally {
        setRunsLoading(false);
        scrapingRunsRequestRef.current = null;
      }
    })();
    scrapingRunsRequestRef.current = request;
    return request;
  }, [api]);

  const loadMoreScrapingRuns = () => {
    if (!runsLoading && hasMoreRuns) {
      fetchScrapingRuns(runsOffset + SCRAPING_RUNS_PAGE_SIZE, true);
    }
  };

  // Fetch recurring schedules and scheduler status
  const fetchSchedules = useCallback(async () => {
    setSchedulesLoading(true);
    setSchedulerStatusLoading(true);
    setScheduleError('');
    setSchedulerStatusError('');
    try {
      const [listResult, statusResult] = await Promise.allSettled([
        api.get('/schedules'),
        api.get('/schedules/status'),
      ]);
      if (listResult.status === 'fulfilled') {
        try {
          const data = expectArrayResponse(listResult.value, '/schedules');
          setSchedules(data);
          setSchedulesUnavailable(false);
        } catch (err) {
          setScheduleError(err.message);
        }
      } else {
        const listError = listResult.reason;
        setScheduleError(listError?.message || 'Unable to load saved schedules.');
        if (listError?.status === 503) {
          setSchedulesUnavailable(true);
        }
      }
      if (statusResult.status === 'fulfilled') {
        try {
          setSchedulerStatus(expectSchedulerStatus(statusResult.value));
        } catch (err) {
          setSchedulerStatusError(err.message);
        }
      } else if (statusResult.status === 'rejected') {
        setSchedulerStatusError(statusResult.reason?.message || 'Unable to load scheduler status.');
      }
    } catch (err) {
      console.error('Error fetching schedules:', err);
      setScheduleError(err.message || 'Unable to load saved schedules.');
    } finally {
      setSchedulesLoading(false);
      setSchedulerStatusLoading(false);
    }
  }, [api]);

  // Fetch dashboard analytics
  const fetchAnalytics = useCallback(() => {
    if (analyticsRequestRef.current) return analyticsRequestRef.current;
    setAnalyticsLoading(true);
    setAnalyticsError('');
    const request = (async () => {
      try {
        const data = expectDashboardAnalytics(await api.get('/analytics/dashboard'));
        setAnalytics(data);
      } catch (err) {
        console.error('Error fetching dashboard analytics:', err);
        setAnalyticsError(err.message || 'Unable to load dashboard analytics.');
      } finally {
        setAnalyticsLoading(false);
        analyticsRequestRef.current = null;
      }
    })();
    analyticsRequestRef.current = request;
    return request;
  }, [api]);

  // Fetch daily opportunities
  const fetchDailyOpportunities = useCallback((dateValue = dailyDateRef.current) => {
    if (!dateValue) return Promise.resolve();
    if (dailyRequestRef.current?.key === dateValue) {
      return dailyRequestRef.current.promise;
    }

    const requestSequence = ++dailyRequestSequenceRef.current;
    setDailyLoading(true);
    setDailyError('');

    const request = (async () => {
      try {
        const params = new URLSearchParams({ date: dateValue });
        const data = expectDailyOpportunitiesResponse(
          await api.get(`/analytics/daily-opportunities?${params.toString()}`),
        );
        if (requestSequence === dailyRequestSequenceRef.current) {
          setDailyData(data);
          setShowAllDailyProjects(false);
        }
      } catch (err) {
        console.error('Error fetching daily opportunities:', err);
        if (requestSequence === dailyRequestSequenceRef.current) {
          setDailyError(err.message || 'Unable to load daily opportunities.');
        }
      } finally {
        if (dailyRequestRef.current?.sequence === requestSequence) {
          dailyRequestRef.current = null;
          setDailyLoading(false);
        }
      }
    })();

    dailyRequestRef.current = { key: dateValue, sequence: requestSequence, promise: request };
    return request;
  }, [api]);

  // Fetch notifications
  const fetchNotifications = useCallback(async () => {
    if (!token) return;
    setNotifsLoading(true);
    setNotifsError('');
    try {
      const data = expectNotificationList(await api.get('/notifications'));
      setNotifications(data.notifications);
      setUnreadNotifsCount(data.unread_count);
    } catch (err) {
      console.error('Error fetching notifications:', err);
      setNotifsError(err.message || 'Unable to load notifications.');
      if (err?.isPermissionError) {
        setError(err.message);
      }
    } finally {
      setNotifsLoading(false);
    }
  }, [token, api]);

  // Refresh entire workspace
  const refreshDashboard = useCallback(async () => {
    await Promise.allSettled([
      fetchProjects(0, false),
      fetchAllProjects(),
      fetchSources(),
      fetchScrapingRuns(),
      fetchSchedules(),
      fetchAnalytics(),
      fetchDailyOpportunities(),
      fetchNotifications(),
    ]);
  }, [
    fetchProjects,
    fetchAllProjects,
    fetchSources,
    fetchScrapingRuns,
    fetchSchedules,
    fetchAnalytics,
    fetchDailyOpportunities,
    fetchNotifications,
  ]);

  // Initial authentication verification if token exists
  useEffect(() => {
    if (token) {
      api
        .get('/auth/me')
        .then((userData) => {
          if (userData) {
            setCurrentUser(userData);
            localStorage.setItem('scrapescout_user', JSON.stringify(userData));
          }
        })
        .catch((err) => {
          clearSession(
            err?.isAuthError ? 'Your session has expired. Please sign in again.' : ''
          );
        });
    }
  }, [token, api, clearSession]);

  // Trigger dashboard refresh on login
  useEffect(() => {
    if (isLoggedIn) {
      refreshDashboard();
    }
  }, [isLoggedIn, refreshDashboard]);

  // Default schedule source selection to first active source
  useEffect(() => {
    if (!schedSourceId && sources.length > 0) {
      const truelancer = sources.find(
        (s) => (s.name || '').trim().toLowerCase() === 'truelancer'
      );
      setSchedSourceId((truelancer || sources[0]).id);
    }
  }, [sources, schedSourceId]);

  // Debounced search & filter re-fetch
  useEffect(() => {
    if (!isLoggedIn) return undefined;
    const requestKey = `${buildProjectQueryParams(0, false).toString()}|append:false`;
    if (lastProjectRequestKeyRef.current === requestKey) return undefined;
    const timeoutId = window.setTimeout(() => {
      fetchProjects(0, false);
    }, 300);
    return () => window.clearTimeout(timeoutId);
  }, [
    isLoggedIn,
    searchTerm,
    selectedType,
    selectedCategory,
    selectedTechnology,
    selectedLocation,
    selectedSourceId,
    postedFrom,
    postedTo,
    buildProjectQueryParams,
    fetchProjects,
  ]);

  // Handle Authentication (Login / Register)
  const handleAuthSubmit = async (event) => {
    event.preventDefault();
    setAuthLoading(true);
    setAuthError('');

    const endpoint = authMode === 'login' ? '/auth/login' : '/auth/register';
    const body = authMode === 'login'
      ? { email: authEmail.trim(), password: authPassword }
      : { email: authEmail.trim(), password: authPassword, full_name: authFullName.trim() || undefined };

    try {
      const data = await api.post(endpoint, body, {
        token: '',
        skipAuthErrorHandler: true,
      });
      setToken(data.access_token);
      setCurrentUser(data.user);
      localStorage.setItem('scrapescout_token', data.access_token);
      localStorage.setItem('scrapescout_user', JSON.stringify(data.user));

      setAuthPassword('');
      setSuccessMessage(`Welcome back, ${data.user.full_name || data.user.email}!`);
    } catch (err) {
      console.error('Auth error:', err);
      setAuthError(err.message || 'Authentication failed.');
    } finally {
      setAuthLoading(false);
    }
  };

  // Handle Logout
  const handleLogout = async () => {
    try {
      if (token) {
        await api.post('/auth/logout', undefined, { skipAuthErrorHandler: true });
      }
    } catch (err) {
      console.error('Logout error:', err);
    } finally {
      clearSession();
    }
  };

  // Handle Manual Truelancer Fetch
  const handleManualTruelancerFetch = async (requestOptions = {}) => {
    if (fetchingTruelancer) return;

    const payload =
      requestOptions &&
      typeof requestOptions === 'object' &&
      !('nativeEvent' in requestOptions)
        ? requestOptions
        : {};

    setFetchingTruelancer(true);
    setFetchError('');
    setError('');
    setSuccessMessage('');

    try {
      const result = await api.post('/scrape/truelancer/manual', payload);
      setLastFetchResult(result);
      setSuccessMessage(
        `Truelancer fetch finished (${result.status}): ${result.records_found} found, ${result.inserted} inserted.`
      );
      await refreshDashboard();
    } catch (err) {
      console.error('Manual Truelancer fetch error:', err);
      setFetchError(err.message || 'Manual Truelancer fetch failed.');
    } finally {
      setFetchingTruelancer(false);
    }
  };

  // Handle Notifications (Mark as Read)
  const handleMarkNotifAsRead = async (notifId) => {
    try {
      await api.patch(`/notifications/${notifId}/read`);
      setNotifications((prev) =>
        prev.map((n) => (n.id === notifId ? { ...n, is_read: true } : n))
      );
      setUnreadNotifsCount((count) => Math.max(0, count - 1));
    } catch (err) {
      console.error('Error marking notification as read:', err);
      if (err?.isPermissionError) {
        setError(err.message);
      }
    }
  };

  // Handle Notifications (Mark All as Read)
  const handleMarkAllNotifsRead = async () => {
    try {
      await api.post('/notifications/read-all');
      setNotifications((prev) => prev.map((n) => ({ ...n, is_read: true })));
      setUnreadNotifsCount(0);
    } catch (err) {
      console.error('Error marking all notifications as read:', err);
      if (err?.isPermissionError) {
        setError(err.message);
      }
    }
  };

  // Handle Exports (CSV and Excel)
  const handleExport = async (format = 'csv') => {
    setExportingFormat(format);
    setError('');

    try {
      const params = buildProjectQueryParams(0, true);
      params.set('format', format);

      const blob = await api.getBlob(`/projects/export?${params.toString()}`);
      if (!blob || blob.size === 0) {
        alert('There are no projects matching the active filters to export.');
        return;
      }

      const dateStr = new Date().toISOString().slice(0, 10);
      const filename = `scrapescout-projects-${dateStr}.${format === 'excel' ? 'xlsx' : 'csv'}`;
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setSuccessMessage(`Successfully exported ${filename}`);
    } catch (err) {
      console.error('Export error:', err);
      setError(err.message || 'Unable to export projects.');
    } finally {
      setExportingFormat(null);
    }
  };

  // Handle Add Project
  const handleAddProject = async (event) => {
    event.preventDefault();
    setAddingProject(true);
    setError('');

    try {
      await api.post('/projects', {
        title: newTitle.trim(),
        original_url: newUrl.trim(),
        description: newDescription.trim(),
      });

      setNewTitle('');
      setNewUrl('');
      setNewDescription('');
      setSuccessMessage('Opportunity successfully added!');
      await refreshDashboard();
    } catch (err) {
      console.error('Error adding project:', err);
      setError(err.message || 'Could not add the project record.');
    } finally {
      setAddingProject(false);
    }
  };

  // Handle Delete Project (Admin only)
  const handleDeleteProject = async (id) => {
    if (!isAdmin) {
      alert('Administrator privileges are required to delete projects.');
      return;
    }
    if (!window.confirm('Delete this project opportunity permanently?')) return;

    try {
      await api.del(`/projects/${id}`);
      setSuccessMessage('Project opportunity deleted.');
      await refreshDashboard();
    } catch (err) {
      console.error('Error deleting project:', err);
      setError(err.message || 'Could not delete the project.');
    }
  };

  // Reset all search and filter fields
  const handleResetFilters = () => {
    setSearchTerm('');
    setSelectedType('All');
    setSelectedCategory('All');
    setSelectedTechnology('All');
    setSelectedLocation('');
    setSelectedSourceId('All');
    setPostedFrom('');
    setPostedTo('');
  };

  // Load more pagination
  const loadMoreProjects = () => {
    if (!loading && hasMore) {
      fetchProjects(offset + PAGE_SIZE, true);
    }
  };

  // Schedule Management Handlers
  const reportScheduleMutationError = (err, fallbackMessage) => {
    setScheduleError(err?.message || fallbackMessage);
    if (err?.status === 503) {
      setSchedulesUnavailable(true);
      setSchedules([]);
    }
  };

  const resetScheduleForm = () => {
    setEditingScheduleId(null);
    setSchedName('Truelancer Recurring Sync');
    setSchedFrequency('daily');
    setSchedTimeOfDay('09:00');
    setSchedWeekdays([0, 2, 4]);
    setSchedDayOfMonth(1);
    setSchedCustomType('cron');
    setSchedCronExpr('0 */6 * * *');
    setSchedIntervalMinutes(60);
    setSchedTimezone('Asia/Kolkata');
    setSchedMaxPages(3);
    setSchedMinInterval(1.0);
    setSchedEnabled(true);
    setScheduleError('');
  };

  const handleEditSchedule = (sched) => {
    setEditingScheduleId(sched.id);
    setSchedSourceId(sched.source_id);
    setSchedName(sched.name);
    setSchedFrequency(sched.frequency || 'daily');
    setSchedTimeOfDay(sched.time_of_day || '09:00');
    setSchedWeekdays(Array.isArray(sched.weekdays) && sched.weekdays.length ? sched.weekdays : [0]);
    setSchedDayOfMonth(sched.day_of_month || 1);
    if (sched.cron_expression) {
      setSchedCustomType('cron');
      setSchedCronExpr(sched.cron_expression);
    } else if (sched.interval_minutes) {
      setSchedCustomType('interval');
      setSchedIntervalMinutes(sched.interval_minutes);
    }
    setSchedTimezone(sched.timezone || 'Asia/Kolkata');
    setSchedMaxPages(sched.max_pages || 3);
    setSchedMinInterval(sched.min_request_interval ?? 1.0);
    setSchedEnabled(Boolean(sched.is_enabled));
    setScheduleError('');
  };

  const handleToggleWeekday = (dayVal) => {
    setSchedWeekdays((prev) =>
      prev.includes(dayVal)
        ? prev.filter((d) => d !== dayVal)
        : [...prev, dayVal].sort((a, b) => a - b)
    );
  };

  const handleSaveSchedule = async (event) => {
    event.preventDefault();
    if (schedulesUnavailable) return;
    if (!schedName.trim()) {
      setScheduleError('Enter a name for this schedule.');
      return;
    }
    if (schedFrequency === 'weekly' && schedWeekdays.length === 0) {
      setScheduleError('Select at least one weekday for a weekly schedule.');
      return;
    }
    setSavingSchedule(true);
    setScheduleError('');

    const payload = {
      source_id: schedSourceId,
      name: schedName.trim(),
      frequency: schedFrequency,
      time_of_day: schedTimeOfDay,
      weekdays: schedFrequency === 'weekly' ? schedWeekdays : null,
      day_of_month: schedFrequency === 'monthly' ? Number(schedDayOfMonth) : null,
      cron_expression:
        schedFrequency === 'custom' && schedCustomType === 'cron'
          ? schedCronExpr.trim()
          : null,
      interval_minutes:
        schedFrequency === 'custom' && schedCustomType === 'interval'
          ? Number(schedIntervalMinutes)
          : null,
      timezone: schedTimezone.trim() || 'Asia/Kolkata',
      max_pages: Number(schedMaxPages),
      min_request_interval: Number(schedMinInterval),
      is_enabled: schedEnabled,
    };

    try {
      if (editingScheduleId) {
        await api.patch(`/schedules/${editingScheduleId}`, payload);
      } else {
        await api.post('/schedules', payload);
      }

      setSuccessMessage(editingScheduleId ? 'Schedule updated.' : 'Schedule created.');
      resetScheduleForm();
      await Promise.allSettled([fetchSchedules(), fetchAnalytics()]);
    } catch (err) {
      reportScheduleMutationError(err, 'Unable to save schedule.');
    } finally {
      setSavingSchedule(false);
    }
  };

  const handleToggleSchedule = async (sched) => {
    if (schedulesUnavailable) return;
    const action = sched.is_enabled ? 'pause' : 'resume';
    try {
      await api.post(`/schedules/${sched.id}/${action}`);
      setSuccessMessage(`Schedule ${sched.is_enabled ? 'paused' : 'resumed'}.`);
      await Promise.allSettled([fetchSchedules(), fetchAnalytics()]);
    } catch (err) {
      reportScheduleMutationError(err, 'Unable to update schedule status.');
    }
  };

  const handleDeleteSchedule = async (schedId) => {
    if (schedulesUnavailable) return;
    if (!window.confirm('Delete this recurring schedule?')) return;
    try {
      await api.del(`/schedules/${schedId}`);
      setSuccessMessage('Schedule deleted.');
      await Promise.allSettled([fetchSchedules(), fetchAnalytics()]);
    } catch (err) {
      reportScheduleMutationError(err, 'Unable to delete schedule.');
    }
  };

  // Derived filter metadata
  const projectTypes = useMemo(() => {
    const types = new Set(
      allProjects
        .map((p) => p.project_type)
        .filter((val) => typeof val === 'string' && val.trim())
    );
    return Array.from(types).sort();
  }, [allProjects]);

  const categories = useMemo(() => {
    const cats = new Set(
      allProjects
        .map((p) => p.category)
        .filter((val) => typeof val === 'string' && val.trim())
    );
    return Array.from(cats).sort();
  }, [allProjects]);

  const technologies = useMemo(() => {
    const techs = new Set();
    allProjects.forEach((p) => {
      const req = p.required_technologies || p.required_technology;
      if (Array.isArray(req)) {
        req.forEach((t) => t && techs.add(String(t).trim()));
      } else if (typeof req === 'string' && req.trim()) {
        req.split(',').forEach((t) => techs.add(t.trim()));
      }
    });
    return Array.from(techs).sort();
  }, [allProjects]);

  const sourceNameById = useMemo(() => {
    const lookup = {};
    sources.forEach((src) => {
      if (src.id) lookup[src.id] = src.name;
    });
    return lookup;
  }, [sources]);

  const truelancerSource = useMemo(() => {
    return sources.find(
      (s) => (s.name || '').trim().toLowerCase() === 'truelancer'
    ) || null;
  }, [sources]);

  const typeCounts = analytics?.projects_by_type || {};
  const runCounts = analytics?.scraping_runs || {};
  const duplicateProjectsCount = allProjects.filter((p) => p.is_duplicate === true).length;
  const upcomingSchedules = analytics?.upcoming_schedules || [];

  const stats = [
    { label: 'Total Projects', value: analytics?.total_projects ?? '—' },
    { label: 'Discovered Today', value: analytics?.projects_today ?? '—' },
    { label: 'Inserted Today', value: analytics?.inserted_today ?? analytics?.projects_today ?? '—' },
    { label: 'Duplicates Skipped', value: analytics?.duplicates_skipped ?? duplicateProjectsCount },
    { label: 'Active Sources', value: analytics?.active_sources_count ?? sources.length },
    { label: 'Web Projects', value: typeCounts.Web ?? 0 },
    { label: 'App Projects', value: typeCounts.Mobile ?? typeCounts.App ?? 0 },
    { label: 'Web & App Projects', value: typeCounts.Both ?? 0 },
  ];

  const renderProjectCard = (project) => (
    <article key={project.id} className="project-card">
      <div>
        <h4>{formatField(project.title)}</h4>
        <p className="project-desc">{formatField(project.description)}</p>

        <div className="project-meta-list">
          <p><strong>Project Type:</strong> {formatField(project.project_type)}</p>
          <p><strong>Required Technologies:</strong> {formatField(project.required_technologies ?? project.required_technology)}</p>
          <p><strong>Client:</strong> {formatField(project.client_name)}</p>
          <p><strong>Location:</strong> {formatField(project.location)}</p>
          <p>
            <strong>Budget:</strong>{' '}
            {project.budget == null || project.budget === ''
              ? 'Not specified'
              : `${formatField(project.budget)} ${project.currency || ''}`.trim()}
          </p>
          <p><strong>Category:</strong> {formatField(project.category)}</p>
          <p><strong>Confidence Score:</strong> {formatField(project.confidence_score)}</p>
          <p><strong>Posted Date:</strong> {formatField(project.posted_date)}</p>
          <p>
            <strong>Duplicate:</strong>{' '}
            {project.is_duplicate ? 'Yes' : 'No'}
          </p>
        </div>
      </div>

      <div className="card-footer">
        <div className="schedule-card-actions">
          <button
            type="button"
            className="secondary-btn"
            onClick={() => setSelectedProject(project)}
          >
            Details
          </button>
          {project.original_url && (
            <a
              href={project.original_url}
              target="_blank"
              rel="noreferrer"
              className="link-btn"
            >
              View Source ↗
            </a>
          )}
        </div>

        {isAdmin ? (
          <button
            type="button"
            className="delete-btn"
            onClick={() => handleDeleteProject(project.id)}
          >
            Delete
          </button>
        ) : (
          <span className="muted-text" style={{ fontSize: '0.75rem' }}>
            Viewer Access
          </span>
        )}
      </div>
    </article>
  );

  const renderManualFetchPanel = () => (
    <section className="fetch-hero-panel" aria-label="Manual Truelancer Fetch">
      <div className="fetch-hero-top">
        <div className="fetch-hero-copy">
          <h3>Truelancer Live Fetch</h3>
          <p>
            Run the configured Truelancer scraping pipeline on demand using ScraperAPI,
            keyword classification, deduplication, and Supabase persistence.
          </p>
        </div>

        <div className="fetch-actions">
          <button
            type="button"
            className="primary-btn"
            onClick={handleManualTruelancerFetch}
            disabled={fetchingTruelancer}
            title="Fetch projects from Truelancer"
          >
            {fetchingTruelancer ? 'Fetching from Truelancer...' : 'Fetch from Truelancer'}
          </button>
        </div>
      </div>

      <StatusBanner
        type="error"
        message={fetchError}
        onDismiss={() => setFetchError('')}
        dismissLabel="Dismiss fetch error"
      />

      {lastFetchResult && (
        <div className="fetch-summary-grid" aria-label="Manual fetch summary">
          <div className="fetch-metric">
            <span>Run Status</span>
            <strong>{lastFetchResult.status}</strong>
          </div>
          <div className="fetch-metric">
            <span>Records Found</span>
            <strong>{lastFetchResult.records_found}</strong>
          </div>
          <div className="fetch-metric">
            <span>Projects Inserted</span>
            <strong>{lastFetchResult.inserted}</strong>
          </div>
          <div className="fetch-metric">
            <span>Duplicates Skipped</span>
            <strong>{lastFetchResult.duplicate_skipped}</strong>
          </div>
          <div className="fetch-metric">
            <span>Irrelevant Skipped</span>
            <strong>{lastFetchResult.irrelevant_skipped}</strong>
          </div>
          <div className="fetch-metric">
            <span>Invalid / Missing URL</span>
            <strong>
              {(lastFetchResult.missing_url_skipped || 0) + (lastFetchResult.invalid_skipped || 0)}
            </strong>
          </div>
          <div className="fetch-metric">
            <span>Failed Submissions</span>
            <strong>{lastFetchResult.failed}</strong>
          </div>
        </div>
      )}
    </section>
  );

  // If not logged in, render the Authentication Screen
  if (!isLoggedIn) {
    return (
      <div className="login-container" data-theme={theme}>
        <div className="login-theme-corner">
          <button
            type="button"
            className="theme-toggle-btn"
            onClick={toggleTheme}
            aria-label="Toggle color theme"
          >
            {theme === 'dark' ? '☀️ Light Mode' : '🌙 Dark Mode'}
          </button>
        </div>

        <div className="login-card">
          <div className="login-brand">
            <div className="brand-icon">SS</div>
            <h2>ScrapeScout</h2>
          </div>
          <p className="login-subtitle">
            Sign in to discover and manage freelance project opportunities
          </p>

          <div className="auth-tabs" role="group" aria-label="Choose sign-in or registration">
            <button
              type="button"
              className={`auth-tab ${authMode === 'login' ? 'active' : ''}`}
              aria-pressed={authMode === 'login'}
              onClick={() => { setAuthMode('login'); setAuthError(''); }}
            >
              Sign In
            </button>
            <button
              type="button"
              className={`auth-tab ${authMode === 'register' ? 'active' : ''}`}
              aria-pressed={authMode === 'register'}
              onClick={() => { setAuthMode('register'); setAuthError(''); }}
            >
              Register
            </button>
          </div>

          {authError && <div className="error-text" role="alert">{authError}</div>}

          <form onSubmit={handleAuthSubmit}>
            {authMode === 'register' && (
              <div className="form-group">
                <label htmlFor="authFullName">Full name</label>
                <input
                  id="authFullName"
                  type="text"
                  placeholder="Full Name"
                  autoComplete="name"
                  value={authFullName}
                  onChange={(e) => setAuthFullName(e.target.value)}
                />
              </div>
            )}

            <div className="form-group">
              <label htmlFor="authEmail">Email address</label>
              <input
                id="authEmail"
                type="email"
                placeholder="Email address"
                autoComplete="email"
                value={authEmail}
                onChange={(e) => setAuthEmail(e.target.value)}
                required
              />
            </div>

            <div className="form-group">
              <label htmlFor="authPassword">Password</label>
              <input
                id="authPassword"
                type="password"
                placeholder="Password (minimum 6 characters)"
                autoComplete={authMode === 'login' ? 'current-password' : 'new-password'}
                value={authPassword}
                onChange={(e) => setAuthPassword(e.target.value)}
                required
                minLength={6}
              />
            </div>

            <button type="submit" className="submit-btn" disabled={authLoading}>
              {authLoading ? 'Authenticating...' : authMode === 'login' ? 'Access Workspace' : 'Create Account'}
            </button>
          </form>

          <p className="login-note">
            Accounts are not provided with a default password. Sign in using credentials registered for this workspace; ask an administrator to provision an account if needed.
          </p>
        </div>
      </div>
    );
  }

  const activeMeta = PAGE_META[activePage] || PAGE_META.dashboard;

  return (
    <div className="app-shell" data-theme={theme}>
      {/* Sidebar Navigation */}
      {mobileNavOpen && (
        <button
          type="button"
          className="mobile-nav-backdrop"
          aria-label="Close navigation menu"
          onClick={() => {
            sidebarCloseFocusTargetRef.current = mobileMenuButtonRef.current;
            setMobileNavOpen(false);
          }}
        />
      )}
      <aside id="app-sidebar" ref={sidebarRef} className={`sidebar ${mobileNavOpen ? 'open' : ''}`} aria-label="Main navigation">
        <div className="sidebar-brand">
          <div className="brand-icon">SS</div>
          <div>
            <h2>ScrapeScout</h2>
            <span>Lead Discovery</span>
          </div>
        </div>

        <nav className="sidebar-nav">
          {NAV_ITEMS.map((item, index) => (
            <button
              key={item.id}
              ref={index === 0 ? firstSidebarItemRef : undefined}
              type="button"
              className={`nav-item ${activePage === item.id ? 'active' : ''}`}
              aria-current={activePage === item.id ? 'page' : undefined}
              onClick={() => {
                setActivePage(item.id);
                sidebarCloseFocusTargetRef.current = document.getElementById('active-page-heading');
                setMobileNavOpen(false);
              }}
            >
              <span className="nav-icon" aria-hidden="true">{item.icon}</span>
              <span>{item.label}</span>
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="sidebar-source-pill">
            <span>
              <span className={`status-dot ${truelancerSource ? 'online' : 'offline'}`} />
              Truelancer
            </span>
            <strong>{truelancerSource ? 'Connected' : 'Pending'}</strong>
          </div>
        </div>
      </aside>

      {/* Main Workspace */}
      <div className="main-workspace" ref={mainWorkspaceRef}>
        {/* Top Bar */}
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="mobile-menu-btn"
              ref={mobileMenuButtonRef}
              onClick={() => setMobileNavOpen((open) => !open)}
              aria-label="Toggle navigation menu"
              aria-controls="app-sidebar"
              aria-expanded={mobileNavOpen}
            >
              ☰
            </button>
            <div className="page-title-block">
              <h1 id="active-page-heading" tabIndex="-1">{activeMeta.title}</h1>
              <p>{activeMeta.subtitle}</p>
            </div>
          </div>

          <div className="user-controls">
            <button
              type="button"
              className="theme-toggle-btn"
              onClick={toggleTheme}
              aria-label="Toggle color theme"
            >
              {theme === 'dark' ? '☀️ Light' : '🌙 Dark'}
            </button>

            {/* Notifications Bell */}
            <div className="notif-container">
              <button
                type="button"
                className="notif-btn"
                ref={notificationButtonRef}
                onClick={() => setShowNotifications(!showNotifications)}
                aria-label="View notifications"
                aria-expanded={showNotifications}
                aria-controls="notification-dropdown"
              >
                🔔
                {unreadNotifsCount > 0 && (
                  <span className="notif-badge">{unreadNotifsCount}</span>
                )}
              </button>

              {showNotifications && (
                <div className="notif-dropdown" id="notification-dropdown" role="region" aria-label="Recent notifications">
                  <div className="notif-header">
                    <h4>Notifications ({notifications.length})</h4>
                    <div className="schedule-card-actions">
                      {unreadNotifsCount > 0 && (
                        <button
                          type="button"
                          className="mark-all-btn"
                          onClick={handleMarkAllNotifsRead}
                        >
                          Mark all as read
                        </button>
                      )}
                      <button
                        type="button"
                        className="mark-all-btn"
                        onClick={() => {
                          setShowNotifications(false);
                          setActivePage('notifications');
                        }}
                      >
                        Open Center
                      </button>
                    </div>
                  </div>

                  {notifsError && (
                    <div role="alert" className="error-banner">
                      <span>{notifsError} Previously loaded notifications are retained.</span>
                      <button
                        type="button"
                        className="secondary-btn"
                        onClick={fetchNotifications}
                        disabled={notifsLoading}
                      >
                        {notifsLoading ? 'Retrying...' : 'Retry notifications'}
                      </button>
                    </div>
                  )}
                  {notifsLoading && notifications.length === 0 ? (
                    <p className="empty-state">Loading notifications...</p>
                  ) : notifications.length === 0 ? (
                    notifsError ? null : <p className="empty-state">No notifications yet.</p>
                  ) : (
                    <div className="notif-list">
                      {notifications.map((notif) => (
                        <div
                          key={notif.id}
                          className={`notif-card ${!notif.is_read ? 'unread' : ''}`}
                        >
                          <div className="notif-card-header">
                            <span className="notif-title">{notif.title}</span>
                            {!notif.is_read && (
                              <button
                                type="button"
                                className="notif-mark-btn"
                                onClick={() => handleMarkNotifAsRead(notif.id)}
                              >
                                Mark read
                              </button>
                            )}
                          </div>
                          <p className="notif-message">{notif.message}</p>
                          <div className="notif-meta">
                            <span>{notif.type || 'info'}</span>
                            <span>
                              {notif.created_at
                                ? new Date(notif.created_at).toLocaleTimeString([], {
                                    hour: '2-digit',
                                    minute: '2-digit',
                                  })
                                : ''}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="user-badge">
              <span>{currentUser.full_name || currentUser.email}</span>
              <span className={`role-badge ${currentUser.role || 'viewer'}`}>
                {currentUser.role || 'viewer'}
              </span>
            </div>

            <button type="button" className="logout-btn" onClick={handleLogout}>
              Sign Out
            </button>
          </div>
        </header>

        {/* Page Content */}
        <main className="page-content">
          <StatusBanner type="error" message={error} onDismiss={() => setError('')} />
          <StatusBanner
            type="success"
            message={successMessage}
            onDismiss={() => setSuccessMessage('')}
          />

          {/* ==================== PAGE: DASHBOARD ==================== */}
          {activePage === 'dashboard' && (
            <>
              {renderManualFetchPanel()}

              <section className="stats-grid" aria-label="Dashboard statistics">
                {stats.map((stat) => (
                  <div className="stat-card" key={stat.label}>
                    <p>{stat.label}</p>
                    <h2>{analyticsLoading && stat.value === '—' ? '...' : analyticsError && !analytics ? 'Unavailable' : stat.value}</h2>
                  </div>
                ))}
              </section>
              {analyticsError && (
                <div className="panel" aria-label="Dashboard analytics error">
                  <StatusBanner type="error" message={analyticsError} />
                  <button
                    type="button"
                    className="secondary-btn"
                    onClick={fetchAnalytics}
                    disabled={analyticsLoading}
                  >
                    {analyticsLoading ? 'Retrying...' : 'Retry analytics'}
                  </button>
                </div>
              )}

              <DashboardDistributions
                projects={allProjects}
                loading={allProjectsStatus === 'loading' && allProjects.length === 0}
                error={allProjectsStatus === 'error' && allProjects.length === 0 ? allProjectsError : ''}
              />
              {allProjectsStatus === 'error' && allProjects.length > 0 && (
                <StatusBanner
                  type="error"
                  message={`${allProjectsError} Showing previously loaded project data, which may be stale.`}
                />
              )}
              {allProjectsStatus === 'error' && (
                <button
                  type="button"
                  className="secondary-btn"
                  onClick={fetchAllProjects}
                  disabled={allProjectsStatus === 'loading'}
                >
                  Retry full project list
                </button>
              )}

              <div className="dashboard-two-col">
                {/* Opportunities by Active Source */}
                <section className="panel">
                  <div className="panel-header">
                    <h3 className="panel-title">Opportunities by Active Source</h3>
                    <button
                      type="button"
                      className="secondary-btn"
                      onClick={() => setActivePage('sources')}
                    >
                      View Sources
                    </button>
                  </div>

                  {analytics?.projects_by_source?.length ? (
                    <div className="source-list">
                      {analytics.projects_by_source.map((source) => (
                        <div className="source-item" key={source.source_name}>
                          <span>{source.source_name}</span>
                          <strong>{source.project_count}</strong>
                        </div>
                      ))}
                    </div>
                  ) : analyticsError ? (
                    <p className="error-text" role="alert">Source statistics are unavailable because dashboard analytics could not be loaded.</p>
                  ) : (
                    <p className="muted-text">
                      {analyticsLoading ? 'Loading source statistics...' : 'No active source statistics are available.'}
                    </p>
                  )}
                </section>

                {/* Recent Scraping Activity */}
                <section className="panel">
                  <div className="panel-header">
                    <h3 className="panel-title">Recent Scraping Activity</h3>
                    <button
                      type="button"
                      className="secondary-btn"
                      onClick={() => setActivePage('activity')}
                    >
                      View All Runs
                    </button>
                  </div>

                  {analyticsError ? (
                    <div>
                      <p className="error-text" role="alert">Run statistics could not be refreshed. Retry dashboard analytics to update them.</p>
                      <button type="button" className="secondary-btn" onClick={fetchAnalytics} disabled={analyticsLoading}>
                        {analyticsLoading ? 'Retrying...' : 'Retry analytics'}
                      </button>
                    </div>
                  ) : <div className="source-list">
                    <div className="source-item">
                      <span>Total Runs</span>
                      <strong>{runCounts.total ?? 0}</strong>
                    </div>
                    <div className="source-item">
                      <span>Successful</span>
                      <span className="badge badge-success">{runCounts.successful ?? 0}</span>
                    </div>
                    <div className="source-item">
                      <span>Failed</span>
                      <span className="badge badge-danger">{runCounts.failed ?? 0}</span>
                    </div>
                    <div className="source-item">
                      <span>Running</span>
                      <span className="badge badge-info">{runCounts.running ?? 0}</span>
                    </div>
                  </div>}
                </section>
              </div>

              {/* Upcoming Scheduled Executions */}
              <section className="panel" aria-label="Upcoming Scheduled Executions">
                <div className="panel-header">
                  <h3 className="panel-title">
                    Upcoming Scheduled Executions
                    <span className={`badge ${analyticsError && !analytics ? 'badge-warning' : analytics?.scheduler_enabled ? 'badge-success' : 'badge-neutral'}`}>
                      {analyticsError && !analytics ? 'Status Unavailable' : analytics?.scheduler_enabled ? 'Auto-Runner Active' : 'Auto-Runner Disabled'}
                    </span>
                  </h3>
                  <button
                    type="button"
                    className="secondary-btn"
                    onClick={() => setActivePage('scheduler')}
                  >
                    Manage Schedules
                  </button>
                </div>

                {analyticsLoading && !analytics ? (
                  <p className="empty-state" role="status">Loading upcoming schedules...</p>
                ) : analyticsError ? (
                  <div>
                    <StatusBanner type="error" message="Upcoming schedules could not be refreshed from dashboard analytics." />
                    <button type="button" className="secondary-btn" onClick={fetchAnalytics} disabled={analyticsLoading}>
                      {analyticsLoading ? 'Retrying...' : 'Retry analytics'}
                    </button>
                  </div>
                ) : upcomingSchedules.length === 0 ? (
                  <p className="empty-state">
                    No active recurring schedules configured. Create one in the Scheduler tab.
                  </p>
                ) : (
                  <div className="source-list">
                    {upcomingSchedules.map((item) => (
                      <div className="source-item" key={item.id}>
                        <div>
                          <strong>{item.name}</strong>
                          <p className="muted-text" style={{ fontSize: '0.8rem' }}>
                            {sourceNameById[item.source_id] || 'Truelancer'} · {item.frequency} ({item.timezone})
                          </p>
                        </div>
                        <div style={{ textAlign: 'right' }}>
                          <span className="badge badge-info">
                            Next: {formatTimestamp(item.next_run_at)}
                          </span>
                          {item.last_run_status && (
                            <p className="muted-text" style={{ fontSize: '0.75rem', marginTop: 4 }}>
                              Last: {item.last_run_status}
                            </p>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              {/* Daily Project Opportunities (Asia/Kolkata) */}
              <section className="panel">
                <div className="daily-heading">
                  <div>
                    <h3 className="panel-title">{dailyData?.title || 'Daily Project Opportunities'}</h3>
                    <p className="muted-text">
                      Consolidated non-duplicate opportunities compiled per Asia/Kolkata day.
                    </p>
                  </div>

                  <div className="date-control">
                    <label htmlFor="dailyDate">Select Date</label>
                    <input
                      id="dailyDate"
                      type="date"
                      value={dailyDate}
                      onChange={(e) => {
                        setDailyDate(e.target.value);
                        if (e.target.value) fetchDailyOpportunities(e.target.value);
                      }}
                    />
                  </div>
                </div>

                {dailyLoading && !dailyData ? (
                  <p className="empty-state">Loading daily opportunities...</p>
                ) : dailyData ? (
                  <>
                    {dailyLoading && (
                      <p className="muted-text" role="status">
                        Refreshing daily opportunities; previously loaded results remain visible.
                      </p>
                    )}
                    {dailyError && (
                      <p className="error-text" role="alert">
                        {dailyError} Previously loaded opportunities are retained and may be stale.
                      </p>
                    )}
                    <div className="daily-meta">
                      <strong>{dailyData.total_projects} opportunities</strong>
                      <span>{dailyData.is_historical ? 'Historical Results' : "Today's Discovered Leads"}</span>
                      <span>{dailyData.timezone}</span>
                    </div>

                    {dailyData.projects?.length ? (
                      <>
                        <div className="daily-project-list">
                          {(showAllDailyProjects
                            ? dailyData.projects
                            : dailyData.projects.slice(0, 6)
                          ).map((project) => (
                          <article className="daily-project" key={project.id}>
                            <div>
                              <h4>{formatField(project.title)}</h4>
                              <p>{formatField(project.description)}</p>
                              <span className="daily-project-type">{formatField(project.project_type)}</span>
                            </div>
                            {project.original_url && (
                              <a href={project.original_url} target="_blank" rel="noreferrer" className="link-btn">
                                View Source ↗
                              </a>
                            )}
                          </article>
                          ))}
                        </div>
                        {dailyData.projects.length > 6 && (
                          <button
                            type="button"
                            className="secondary-btn daily-view-toggle"
                            onClick={() => setShowAllDailyProjects((visible) => !visible)}
                          >
                            {showAllDailyProjects ? 'Show fewer' : `View all ${dailyData.projects.length} opportunities`}
                          </button>
                        )}
                      </>
                    ) : (
                      <p className="empty-state">No non-duplicate opportunities were recorded for this date.</p>
                    )}
                  </>
                ) : dailyError ? (
                  <p className="error-text" role="alert">{dailyError}</p>
                ) : (
                  <p className="empty-state">Select a calendar date to view its compiled opportunities.</p>
                )}
              </section>

              {/* Recent Opportunities Preview */}
              <section className="panel">
                <div className="panel-header">
                  <h3 className="panel-title">
                    Recent Opportunities Preview
                    <span className="count-badge">{projects.length}</span>
                  </h3>
                  <button
                    type="button"
                    className="secondary-btn"
                    onClick={() => setActivePage('projects')}
                  >
                    Browse All Projects
                  </button>
                </div>

                {loading && projects.length === 0 ? (
                  <p className="empty-state">Loading discovered project opportunities...</p>
                ) : projectsError && projects.length === 0 ? (
                  <div>
                    <StatusBanner type="error" message={projectsError} />
                    <button type="button" className="secondary-btn" onClick={() => fetchProjects(0, false)} disabled={loading}>
                      {loading ? 'Retrying...' : 'Retry projects'}
                    </button>
                  </div>
                ) : projects.length === 0 ? (
                  <p className="empty-state">No project opportunities available yet.</p>
                ) : (
                  <>
                    {projectsError && <StatusBanner type="error" message={projectsError} />}
                    <div className="projects-grid">
                      {projects.slice(0, 6).map(renderProjectCard)}
                    </div>
                  </>
                )}
              </section>
            </>
          )}

          {/* ==================== PAGE: PROJECTS ==================== */}
          {activePage === 'projects' && (
            <div className="projects-layout">
              <aside className="panel">
                <div className="panel-header">
                  <h3 className="panel-title">Add Opportunity</h3>
                </div>

                <form onSubmit={handleAddProject}>
                  <div className="form-group">
                    <label htmlFor="newTitle">Project Title *</label>
                    <input
                      id="newTitle"
                      type="text"
                      placeholder="e.g. Full-stack React & FastAPI Developer"
                      value={newTitle}
                      onChange={(e) => setNewTitle(e.target.value)}
                      required
                    />
                  </div>

                  <div className="form-group">
                    <label htmlFor="newUrl">Original URL *</label>
                    <input
                      id="newUrl"
                      type="url"
                      placeholder="https://example.com/project/opportunity-123"
                      value={newUrl}
                      onChange={(e) => setNewUrl(e.target.value)}
                      required
                    />
                  </div>

                  <div className="form-group">
                    <label htmlFor="newDescription">Description</label>
                    <textarea
                      id="newDescription"
                      placeholder="Project overview, requirements, deliverables..."
                      value={newDescription}
                      onChange={(e) => setNewDescription(e.target.value)}
                    />
                  </div>

                  <button type="submit" className="submit-btn" disabled={addingProject}>
                    {addingProject ? 'Adding Record...' : '+ Add Opportunity'}
                  </button>
                </form>
              </aside>

              <section className="panel">
                <div className="panel-header">
                  <h3 className="panel-title">
                    <span>Project Listings</span>
                    <span className="count-badge">
                      {projects.length}{hasMore ? '+' : ''} displayed
                    </span>
                  </h3>
                </div>

                <div className="form-group">
                  <label htmlFor="projectSearch">Search Title & Description</label>
                  <input
                    id="projectSearch"
                    type="text"
                    placeholder="Search keyword (e.g. React, Python, Mobile, API)..."
                    value={searchTerm}
                    onChange={(e) => setSearchTerm(e.target.value)}
                  />
                </div>

                <div className="filter-bar">
                  <div className="filters-grid-advanced">
                    <div className="form-group">
                      <label htmlFor="filterType">Project Type</label>
                      <select
                        id="filterType"
                        value={selectedType}
                        onChange={(e) => setSelectedType(e.target.value)}
                      >
                        <option value="All">All Types</option>
                        {projectTypes.length > 0 ? (
                          projectTypes.map((t) => (
                            <option key={t} value={t}>{t}</option>
                          ))
                        ) : (
                          <>
                            <option value="Web">Web</option>
                            <option value="App">App</option>
                            <option value="Both">Web & App (Both)</option>
                          </>
                        )}
                      </select>
                    </div>

                    <div className="form-group">
                      <label htmlFor="filterCategory">Category</label>
                      <select
                        id="filterCategory"
                        value={selectedCategory}
                        onChange={(e) => setSelectedCategory(e.target.value)}
                      >
                        <option value="All">All Categories</option>
                        {categories.map((c) => (
                          <option key={c} value={c}>{c}</option>
                        ))}
                      </select>
                    </div>

                    <div className="form-group">
                      <label htmlFor="filterTech">Technology</label>
                      <select
                        id="filterTech"
                        value={selectedTechnology}
                        onChange={(e) => setSelectedTechnology(e.target.value)}
                      >
                        <option value="All">All Technologies</option>
                        {technologies.map((t) => (
                          <option key={t} value={t}>{t}</option>
                        ))}
                      </select>
                    </div>

                    <div className="form-group">
                      <label htmlFor="filterSource">Source</label>
                      <select
                        id="filterSource"
                        value={selectedSourceId}
                        onChange={(e) => setSelectedSourceId(e.target.value)}
                      >
                        <option value="All">All Sources</option>
                        {sources.map((s) => (
                          <option key={s.id} value={s.id}>{s.name}</option>
                        ))}
                      </select>
                    </div>

                    <div className="form-group">
                      <label htmlFor="filterLocation">Location</label>
                      <input
                        id="filterLocation"
                        type="text"
                        placeholder="e.g. Remote, India, US"
                        value={selectedLocation}
                        onChange={(e) => setSelectedLocation(e.target.value)}
                      />
                    </div>

                    <div className="form-group">
                      <label htmlFor="postedFrom">Posted From</label>
                      <input
                        id="postedFrom"
                        type="date"
                        value={postedFrom}
                        onChange={(e) => setPostedFrom(e.target.value)}
                      />
                    </div>

                    <div className="form-group">
                      <label htmlFor="postedTo">Posted To</label>
                      <input
                        id="postedTo"
                        type="date"
                        value={postedTo}
                        onChange={(e) => setPostedTo(e.target.value)}
                      />
                    </div>
                  </div>

                  <div className="filters-actions">
                    <button
                      type="button"
                      className="reset-btn"
                      onClick={handleResetFilters}
                    >
                      Clear Filters
                    </button>

                    <div className="results-info">
                      Matching Results: <strong>{projects.length}</strong>
                    </div>

                    <div className="export-group">
                      <button
                        type="button"
                        className="export-btn-csv"
                        onClick={() => handleExport('csv')}
                        disabled={Boolean(exportingFormat)}
                      >
                        {exportingFormat === 'csv' ? 'Exporting...' : 'Export CSV'}
                      </button>
                      <button
                        type="button"
                        className="export-btn-excel"
                        onClick={() => handleExport('excel')}
                        disabled={Boolean(exportingFormat)}
                      >
                        {exportingFormat === 'excel' ? 'Exporting...' : 'Export Excel'}
                      </button>
                    </div>
                  </div>
                </div>

                {loading && projects.length === 0 ? (
                  <p className="empty-state">Loading discovered project opportunities...</p>
                ) : projectsError && projects.length === 0 ? (
                  <div>
                    <StatusBanner type="error" message={projectsError} />
                    <button type="button" className="secondary-btn" onClick={() => fetchProjects(0, false)} disabled={loading}>
                      {loading ? 'Retrying...' : 'Retry projects'}
                    </button>
                  </div>
                ) : projects.length === 0 ? (
                  <p className="empty-state">No project opportunities match the active search and filter criteria.</p>
                ) : (
                  <>
                    {projectsError && <StatusBanner type="error" message={projectsError} />}
                    <div className="projects-grid">
                      {projects.map(renderProjectCard)}
                    </div>

                    {hasMore && (
                      <div className="load-more-row">
                        <button
                          type="button"
                          className="load-more-btn"
                          onClick={loadMoreProjects}
                          disabled={loading}
                        >
                          {loading ? 'Loading...' : 'Load More Projects'}
                        </button>
                      </div>
                    )}
                  </>
                )}
              </section>
            </div>
          )}

          {/* ==================== PAGE: SOURCES ==================== */}
          {activePage === 'sources' && (
            <>
              <section className="panel">
                <div className="panel-header">
                  <h3 className="panel-title">Connected & Active Sources</h3>
                  <button
                    type="button"
                    className="primary-btn"
                    onClick={handleManualTruelancerFetch}
                    disabled={fetchingTruelancer}
                  >
                    {fetchingTruelancer ? 'Fetching from Truelancer...' : 'Fetch from Truelancer'}
                  </button>
                </div>

                {sourcesLoading && sources.length === 0 ? (
                  <p className="empty-state" role="status">Loading active sources...</p>
                ) : (
                  <div>
                    {sourcesError && (
                      <>
                        <StatusBanner type="error" message={sourcesError} />
                        <button type="button" className="secondary-btn" onClick={fetchSources} disabled={sourcesLoading}>
                          {sourcesLoading ? 'Retrying...' : 'Retry sources'}
                        </button>
                      </>
                    )}
                    {!sourcesError && sources.length === 0 ? (
                      <p className="empty-state">No active sources are currently configured.</p>
                    ) : sources.length > 0 ? (
                      <div className="sources-cards-grid" style={{ marginTop: sourcesError ? 16 : 0 }}>
                        {sources.map((src) => (
                          <div className="source-card" key={src.id}>
                            <div className="panel-header" style={{ marginBottom: 0 }}>
                              <strong>{src.name}</strong>
                              <span className="badge badge-success">Connected · Active</span>
                            </div>
                            <p className="muted-text">{src.base_url}</p>
                            <div className="project-meta-list">
                              <p><strong>Scraping Type:</strong> {src.scraping_type || 'HTML / JSON'}</p>
                              <p><strong>Interval:</strong> {src.frequency_minutes ? `${src.frequency_minutes} mins` : 'On-demand'}</p>
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : null}
                  </div>
                )}
              </section>

              <section className="panel">
                <div className="panel-header">
                  <h3 className="panel-title">Planned Freelance Sources</h3>
                  <span className="badge badge-neutral">Roadmap</span>
                </div>
                <p className="muted-text" style={{ marginBottom: 16 }}>
                  These freelance platforms are planned for future integration and are not yet connected.
                </p>

                <div className="sources-cards-grid">
                  {PLANNED_SOURCES.map((src) => (
                    <div className="source-card" key={src.name}>
                      <div className="panel-header" style={{ marginBottom: 0 }}>
                        <strong>{src.name}</strong>
                        <span className="badge badge-warning">Planned · Not Connected</span>
                      </div>
                      <p className="muted-text">{src.description}</p>
                      <p className="muted-text" style={{ fontSize: '0.78rem' }}>{src.url}</p>
                    </div>
                  ))}
                </div>
              </section>
            </>
          )}

          {/* ==================== PAGE: SCHEDULER ==================== */}
          {activePage === 'scheduler' && (
            <>
              <section className="panel scheduler-status-panel" aria-label="Scheduler status">
                <div className="panel-header">
                  <h3 className="panel-title">
                    Background Scheduler Status
                  </h3>
                  <div className="scheduler-status-badges">
                    {schedulerStatusLoading ? (
                      <span className="badge badge-info">Checking status...</span>
                    ) : schedulerStatusError ? (
                      <span className="badge badge-warning">Status unavailable</span>
                    ) : (
                      <>
                        <span className={`badge ${schedulerStatus.scheduler_enabled ? 'badge-success' : 'badge-warning'}`}>
                          {schedulerStatus.scheduler_enabled ? 'Automation enabled' : 'Automation disabled'}
                        </span>
                        <span className={`badge ${schedulerStatus.running ? 'badge-success' : 'badge-neutral'}`}>
                          Worker {schedulerStatus.running ? 'running' : 'stopped'}
                        </span>
                      </>
                    )}
                  </div>
                </div>
                <p className="muted-text">
                  Schedule timezone: <strong>{schedulerStatus.default_timezone || 'Asia/Kolkata'}</strong>. Saved schedules are persistent and their next run is calculated by the backend.
                  {!schedulerStatusLoading && !schedulerStatusError && !schedulerStatus.scheduler_enabled && ' Background execution remains paused until SCHEDULER_ENABLED=true is configured on the backend.'}
                </p>
                {schedulerStatusError && <p className="error-text" role="alert">{schedulerStatusError}</p>}
                {schedulesUnavailable && (
                  <p className="scheduler-migration-note" role="status">
                    Persistent schedule storage is unavailable. Schedule creation, editing, pausing, resuming, and deletion are disabled until the backend reports the schedule table is available.
                  </p>
                )}
              </section>

              {scheduleError && (
                <div className="error-banner" role="alert">
                  <span>{scheduleError}{schedules.length ? ' Previously loaded schedules are retained and may be stale.' : ''}</span>
                  <button type="button" onClick={() => setScheduleError('')} aria-label="Dismiss schedule error">×</button>
                </div>
              )}

              <div className="scheduler-layout">
                <aside className="panel">
                  <div className="panel-header">
                    <h3 className="panel-title">
                      {editingScheduleId ? 'Edit Schedule' : 'Create Schedule'}
                    </h3>
                    {editingScheduleId && (
                      <button type="button" className="reset-btn" onClick={resetScheduleForm}>
                        Cancel
                      </button>
                    )}
                  </div>

                  <form onSubmit={handleSaveSchedule}>
                    {schedulesUnavailable && (
                      <p className="muted-text scheduler-form-note">
                        This form is read-only because persistent scheduling is not initialized on the backend.
                      </p>
                    )}
                    <div className="form-group">
                      <label htmlFor="schedName">Schedule Name *</label>
                      <input
                        id="schedName"
                        type="text"
                        value={schedName}
                        onChange={(e) => setSchedName(e.target.value)}
                        required
                      />
                    </div>

                    <div className="form-group">
                      <label htmlFor="schedSource">Active Source *</label>
                      <select
                        id="schedSource"
                        value={schedSourceId}
                        onChange={(e) => setSchedSourceId(e.target.value)}
                        required
                      >
                        {sources.length === 0 ? (
                          <option value="">{sourcesError ? 'Sources could not be loaded' : 'No active sources available'}</option>
                        ) : (
                          sources.map((src) => (
                            <option key={src.id} value={src.id}>
                              {src.name}
                            </option>
                          ))
                        )}
                      </select>
                    </div>
                    {sourcesError && <p className="error-text" role="alert">{sourcesError}</p>}

                    <div className="form-group">
                      <label htmlFor="schedFrequency">Frequency *</label>
                      <select
                        id="schedFrequency"
                        value={schedFrequency}
                        onChange={(e) => setSchedFrequency(e.target.value)}
                      >
                        <option value="daily">Daily</option>
                        <option value="weekly">Weekly</option>
                        <option value="monthly">Monthly</option>
                        <option value="custom">Custom</option>
                      </select>
                    </div>

                    <div className="form-group">
                      <label htmlFor="schedStartDate">Start Date</label>
                      <input
                        id="schedStartDate"
                        type="date"
                        value=""
                        disabled
                        aria-describedby="schedStartDateHelp"
                      />
                      <small id="schedStartDateHelp" className="scheduler-field-note">
                        Start dates are not supported by the current schedule API; the backend calculates the next matching run.
                      </small>
                    </div>

                    {schedFrequency !== 'custom' && (
                      <div className="form-group">
                        <label htmlFor="schedTime">Execution Time (24h) *</label>
                        <input
                          id="schedTime"
                          type="time"
                          value={schedTimeOfDay}
                          onChange={(e) => setSchedTimeOfDay(e.target.value)}
                          required
                        />
                      </div>
                    )}

                    {schedFrequency === 'weekly' && (
                      <div className="form-group">
                        <label>Weekdays *</label>
                        <div className="weekday-picker">
                          {WEEKDAY_LABELS.map((day) => (
                            <button
                              key={day.value}
                              type="button"
                              className={`weekday-chip ${schedWeekdays.includes(day.value) ? 'selected' : ''}`}
                              onClick={() => handleToggleWeekday(day.value)}
                            >
                              {day.label}
                            </button>
                          ))}
                        </div>
                      </div>
                    )}

                    {schedFrequency === 'monthly' && (
                      <div className="form-group">
                        <label htmlFor="schedDayOfMonth">Day of Month (1–31) *</label>
                        <input
                          id="schedDayOfMonth"
                          type="number"
                          min="1"
                          max="31"
                          value={schedDayOfMonth}
                          onChange={(e) => setSchedDayOfMonth(e.target.value)}
                          required
                        />
                      </div>
                    )}

                    {schedFrequency === 'custom' && (
                      <>
                        <div className="form-group">
                          <label htmlFor="schedCustomType">Custom Mode</label>
                          <select
                            id="schedCustomType"
                            value={schedCustomType}
                            onChange={(e) => setSchedCustomType(e.target.value)}
                          >
                            <option value="cron">Cron Expression (5-field)</option>
                            <option value="interval">Interval (Minutes)</option>
                          </select>
                        </div>

                        {schedCustomType === 'cron' ? (
                          <div className="form-group">
                            <label htmlFor="schedCron">Cron Expression *</label>
                            <input
                              id="schedCron"
                              type="text"
                              placeholder="0 */6 * * *"
                              value={schedCronExpr}
                              onChange={(e) => setSchedCronExpr(e.target.value)}
                              required
                            />
                          </div>
                        ) : (
                          <div className="form-group">
                            <label htmlFor="schedIntervalMins">Every N Minutes *</label>
                            <input
                              id="schedIntervalMins"
                              type="number"
                              min="1"
                              value={schedIntervalMinutes}
                              onChange={(e) => setSchedIntervalMinutes(e.target.value)}
                              required
                            />
                          </div>
                        )}
                      </>
                    )}

                    <div className="form-group">
                      <label htmlFor="schedTimezone">Timezone (default Asia/Kolkata)</label>
                      <input
                        id="schedTimezone"
                        type="text"
                        value={schedTimezone}
                        onChange={(e) => setSchedTimezone(e.target.value)}
                      />
                      <small className="scheduler-field-note">Schedule times are interpreted in this timezone.</small>
                    </div>

                    <div className="form-group">
                      <label htmlFor="schedMaxPages">Max Pages</label>
                      <input
                        id="schedMaxPages"
                        type="number"
                        min="1"
                        max="20"
                        value={schedMaxPages}
                        onChange={(e) => setSchedMaxPages(e.target.value)}
                      />
                    </div>

                    <div className="form-group">
                      <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <input
                          type="checkbox"
                          checked={schedEnabled}
                          onChange={(e) => setSchedEnabled(e.target.checked)}
                        />
                        Schedule Enabled
                      </label>
                    </div>

                    <button
                      type="submit"
                      className="submit-btn"
                      disabled={savingSchedule || !schedSourceId || schedulesUnavailable}
                    >
                      {savingSchedule
                        ? 'Saving...'
                        : editingScheduleId
                        ? 'Update Schedule'
                        : 'Save Schedule'}
                    </button>
                  </form>
                </aside>

                <section className="panel">
                  <div className="panel-header">
                    <h3 className="panel-title">
                      Saved Schedules
                      <span className="count-badge">{schedules.length}</span>
                    </h3>
                    <button
                      type="button"
                      className="secondary-btn"
                      onClick={fetchSchedules}
                      disabled={schedulesLoading}
                    >
                      {schedulesLoading ? 'Refreshing...' : 'Refresh'}
                    </button>
                  </div>

                  {schedulesLoading && schedules.length === 0 ? (
                    <p className="empty-state">Loading schedules...</p>
                  ) : scheduleError && schedules.length === 0 ? (
                    <p className="empty-state" role="status">
                      {schedulesUnavailable
                        ? 'Saved schedules are unavailable because persistent schedule storage is not initialized.'
                        : 'Unable to load schedules. Use Refresh to try again.'}
                    </p>
                  ) : schedules.length === 0 ? (
                    <p className="empty-state">No recurring schedules saved yet.</p>
                  ) : (
                    <div className="schedule-cards">
                      {schedules.map((sched) => (
                        <article className="schedule-card" key={sched.id}>
                          <div className="panel-header" style={{ marginBottom: 0 }}>
                            <div>
                              <strong>{sched.name}</strong>
                              <p className="muted-text" style={{ fontSize: '0.82rem' }}>
                                {sourceNameById[sched.source_id] || 'Truelancer'} · {sched.frequency.toUpperCase()} ({sched.timezone})
                              </p>
                            </div>
                            <span className={`badge ${sched.is_enabled ? 'badge-success' : 'badge-neutral'}`}>
                              {sched.is_enabled ? 'Active' : 'Paused'}
                            </span>
                          </div>

                          <div className="project-meta-list">
                            <p><strong>Next Execution:</strong> {sched.is_enabled ? formatTimestamp(sched.next_run_at) : 'Paused'}</p>
                            <p><strong>Last Execution:</strong> {formatTimestamp(sched.last_run_at)}</p>
                            <p><strong>Last Status:</strong> {sched.last_run_status || 'Never run'}</p>
                            {sched.last_error && (
                              <p style={{ color: 'var(--danger-text)' }}>
                                <strong>Last Error:</strong> {sched.last_error}
                              </p>
                            )}
                          </div>

                          <div className="schedule-card-actions">
                            <button
                              type="button"
                              className="secondary-btn"
                              onClick={() => handleToggleSchedule(sched)}
                              disabled={schedulesUnavailable}
                            >
                              {sched.is_enabled ? 'Pause' : 'Resume'}
                            </button>
                            <button
                              type="button"
                              className="secondary-btn"
                              onClick={() => handleEditSchedule(sched)}
                              disabled={schedulesUnavailable}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              className="delete-btn"
                              onClick={() => handleDeleteSchedule(sched.id)}
                              disabled={schedulesUnavailable}
                            >
                              Delete
                            </button>
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                </section>
              </div>
            </>
          )}

          {/* ==================== PAGE: SCRAPING ACTIVITY ==================== */}
          {activePage === 'activity' && (
            <>
              {renderManualFetchPanel()}

              <section className="panel">
                <div className="panel-header">
                  <h3 className="panel-title">
                    Scraping Run History
                    <span className="count-badge">{scrapingRuns.length}</span>
                  </h3>
                  <button
                    type="button"
                    className="secondary-btn"
                    onClick={() => fetchScrapingRuns()}
                    disabled={runsLoading}
                  >
                    {runsLoading ? 'Refreshing...' : 'Refresh Runs'}
                  </button>
                </div>

                {runsLoading && scrapingRuns.length === 0 ? (
                  <p className="empty-state">Loading scraping run history...</p>
                ) : runsError && scrapingRuns.length === 0 ? (
                  <div>
                    <StatusBanner type="error" message={runsError} />
                    <button type="button" className="secondary-btn" onClick={() => fetchScrapingRuns()} disabled={runsLoading}>
                      {runsLoading ? 'Retrying...' : 'Retry run history'}
                    </button>
                  </div>
                ) : scrapingRuns.length === 0 ? (
                  <p className="empty-state">No scraping runs have been recorded yet.</p>
                ) : (
                  <>
                    {runsError && <StatusBanner type="error" message={`${runsError} Previously loaded runs are retained and may be stale.`} />}
                    <KeyboardScrollableTable label="Scraping runs table; horizontally scroll to view all columns">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th scope="col">Source</th>
                          <th scope="col">Status</th>
                          <th scope="col">Records Found</th>
                          <th scope="col">Started At</th>
                          <th scope="col">Completed At</th>
                          <th scope="col">Error Details</th>
                        </tr>
                      </thead>
                      <tbody>
                        {scrapingRuns.map((run) => {
                          const statusVal = (run.status || 'UNKNOWN').toUpperCase();
                          const badgeClass =
                            statusVal === 'SUCCESS'
                              ? 'badge-success'
                              : statusVal === 'FAILED'
                              ? 'badge-danger'
                              : 'badge-info';

                          return (
                            <tr key={run.id}>
                              <td>{sourceNameById[run.source_id] || 'Truelancer'}</td>
                              <td>
                                <span className={`badge ${badgeClass}`}>{statusVal}</span>
                              </td>
                              <td>{run.records_found ?? 0}</td>
                              <td>{formatTimestamp(run.started_at)}</td>
                              <td>{formatTimestamp(run.completed_at)}</td>
                              <td className="error-log-cell" title={run.error_log || ''}>
                                {run.error_log || '—'}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                    </KeyboardScrollableTable>
                    {hasMoreRuns && (
                      <button
                        type="button"
                        className="secondary-btn"
                        onClick={loadMoreScrapingRuns}
                        disabled={runsLoading}
                      >
                        {runsLoading ? 'Loading...' : 'Load More Runs'}
                      </button>
                    )}
                  </>
                )}
              </section>
            </>
          )}

          {/* ==================== PAGE: EXPORTS ==================== */}
          {activePage === 'exports' && (
            <section className="panel">
              <div className="panel-header">
                <h3 className="panel-title">Export Freelance Opportunities</h3>
                <span className="count-badge">Uses active filters</span>
              </div>
              <p className="muted-text" style={{ marginBottom: 20 }}>
                Exports respect your active filters and include all matching records, even when they are beyond the projects currently loaded in the list. The export total is calculated in the downloaded file; this page does not estimate it.
              </p>

              <div className="exports-grid">
                <div className="export-card">
                  <div>
                    <h4 style={{ marginBottom: 8 }}>CSV Export (.csv)</h4>
                    <p className="muted-text">
                      Download formula-safe UTF-8 CSV data for spreadsheets, Python scripts, or CRM imports.
                    </p>
                  </div>
                  <button
                    type="button"
                    className="export-btn-csv"
                    onClick={() => handleExport('csv')}
                    disabled={Boolean(exportingFormat)}
                  >
                    {exportingFormat === 'csv' ? 'Exporting...' : 'Export CSV'}
                  </button>
                </div>

                <div className="export-card">
                  <div>
                    <h4 style={{ marginBottom: 8 }}>Excel Workbook (.xlsx)</h4>
                    <p className="muted-text">
                      Generate a styled Microsoft Excel workbook with formatted headers and auto-sized columns.
                    </p>
                  </div>
                  <button
                    type="button"
                    className="export-btn-excel"
                    onClick={() => handleExport('excel')}
                    disabled={Boolean(exportingFormat)}
                  >
                    {exportingFormat === 'excel' ? 'Exporting...' : 'Export Excel'}
                  </button>
                </div>
              </div>
            </section>
          )}

          {/* ==================== PAGE: QUALIFIED LEADS ==================== */}
          {activePage === 'qualified' && (
            <QualifiedLeadsPage
              projects={allProjects}
              projectLoadStatus={allProjectsStatus}
              projectLoadError={allProjectsError}
              onRetryProjectLoad={fetchAllProjects}
              sourceNameById={sourceNameById}
              formatField={formatField}
              onInspectProject={(project) => setSelectedProject(project)}
            />
          )}

          {/* ==================== PAGE: ASSIGNMENTS ==================== */}
          {activePage === 'assignments' && (
            <AssignmentsPage
              api={api}
              isAdmin={isAdmin}
              projects={allProjects}
              projectLoadStatus={allProjectsStatus}
              projectLoadError={allProjectsError}
              onRetryProjectLoad={fetchAllProjects}
              formatField={formatField}
              onInspectProject={(project) => setSelectedProject(project)}
            />
          )}

          {/* ==================== PAGE: NOTIFICATIONS ==================== */}
          {activePage === 'notifications' && (
            <NotificationsPage
              api={api}
              isAdmin={isAdmin}
              formatTimestamp={formatTimestamp}
              onNotificationsSynced={fetchNotifications}
            />
          )}

          {/* ==================== PAGE: TEAM ==================== */}
          {activePage === 'team' && (
            <TeamPage
              api={api}
              isAdmin={isAdmin}
              formatTimestamp={formatTimestamp}
            />
          )}

          {/* ==================== PAGE: AUTOMATION ==================== */}
          {activePage === 'automation' && (
            <AutomationSettingsPage
              api={api}
              isAdmin={isAdmin}
              fetchingTruelancer={fetchingTruelancer}
              lastFetchResult={lastFetchResult}
              fetchError={fetchError}
              onDismissFetchError={() => setFetchError('')}
              onManualFetch={handleManualTruelancerFetch}
              onSourcesChanged={fetchSources}
              onOpenScheduler={() => setActivePage('scheduler')}
              schedulerStatus={schedulerStatus}
              schedulerStatusLoading={schedulerStatusLoading}
              schedulerStatusError={schedulerStatusError}
              schedulesUnavailable={schedulesUnavailable}
              formatTimestamp={formatTimestamp}
            />
          )}

          {/* ==================== PAGE: SETTINGS ==================== */}
          {activePage === 'settings' && (
            <div className="settings-grid">
              <section className="panel">
                <div className="panel-header">
                  <h3 className="panel-title">User Profile</h3>
                </div>
                <div className="project-meta-list">
                  <p><strong>Full Name:</strong> {currentUser.full_name || 'Not specified'}</p>
                  <p><strong>Email:</strong> {currentUser.email}</p>
                  <p><strong>Role:</strong> {currentUser.role || 'viewer'}</p>
                </div>
              </section>

              <section className="panel">
                <div className="panel-header">
                  <h3 className="panel-title">Appearance & Theme</h3>
                </div>
                <p className="muted-text">
                  Choose between Dark Mode and Light Mode. Your preference is saved automatically in your browser.
                </p>
                <div className="theme-options">
                  <button
                    type="button"
                    className={`theme-choice-btn ${theme === 'dark' ? 'active' : ''}`}
                    aria-pressed={theme === 'dark'}
                    onClick={() => setTheme('dark')}
                  >
                    🌙 Dark Mode
                  </button>
                  <button
                    type="button"
                    className={`theme-choice-btn ${theme === 'light' ? 'active' : ''}`}
                    aria-pressed={theme === 'light'}
                    onClick={() => setTheme('light')}
                  >
                    ☀️ Light Mode
                  </button>
                </div>
              </section>

              <section className="panel">
                <div className="panel-header">
                  <h3 className="panel-title">Workspace Preferences</h3>
                </div>
                <div className="project-meta-list">
                  <p><strong>Daily Compilation Timezone:</strong> Asia/Kolkata</p>
                  <p><strong>Active Scraping Source:</strong> Truelancer (Manual On-Demand)</p>
                  <p><strong>Classification Engine:</strong> Python Keyword Classifier</p>
                </div>
              </section>
            </div>
          )}
          {activePage === 'assistant' && React.createElement(AIAssistantPage)}
        </main>
      </div>

      {React.createElement(ChatbotWidget)}

      {selectedProject && (
        <ProjectDetailModal
          projectId={selectedProject.id}
          initialProject={selectedProject}
          sources={sources}
          sourceNameById={sourceNameById}
          api={api}
          formatField={formatField}
          formatTimestamp={formatTimestamp}
          onClose={() => setSelectedProject(null)}
          onProjectUpdated={async (updated) => {
            setSelectedProject(updated);
            setProjects((prev) =>
              prev.map((item) => (item.id === updated.id ? updated : item))
            );
            setAllProjects((prev) =>
              prev.map((item) => (item.id === updated.id ? updated : item))
            );
            await Promise.allSettled([
              fetchAnalytics(),
              fetchDailyOpportunities(dailyDate),
            ]);
          }}
        />
      )}
    </div>
  );
}

export default App;
