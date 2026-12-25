import React, { useCallback, useEffect, useState } from 'react';
import { EmptyState, LoadingState, StatusBanner } from '../components/FeedbackStates';
import { expectArrayResponse, expectNotificationList } from '../services/responseValidation';
import useBusinessDataRefresh from '../hooks/useBusinessDataRefresh';

const TYPE_BADGE_MAP = {
  info: 'badge-info',
  success: 'badge-success',
  warning: 'badge-warning',
  high_priority: 'badge-danger',
};

/**
 * Dedicated Notifications Center page:
 * - Lists user-visible notifications and system broadcasts (GET /notifications)
 * - Filters All vs Unread Only (unread_only query param)
 * - Supports per-user read receipts (PATCH /notifications/{id}/read, POST /notifications/read-all)
 * - Manual broadcasts are available only in the isolated demo runtime. Hosted
 *   notifications are created by audited business events and scoped to recipients.
 */
export default function NotificationsPage({
  api,
  isAdmin,
  demoMode = false,
  formatTimestamp,
  onNotificationsSynced,
}) {
  const [items, setItems] = useState([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [totalCount, setTotalCount] = useState(0);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [searchQuery, setSearchQuery] = useState('');

  // Admin Broadcast Composer State
  const [directoryUsers, setDirectoryUsers] = useState([]);
  const [directoryUsersError, setDirectoryUsersError] = useState('');
  const [title, setTitle] = useState('');
  const [message, setMessage] = useState('');
  const [notifType, setNotifType] = useState('info');
  const [targetUserId, setTargetUserId] = useState('');
  const [linkUrl, setLinkUrl] = useState('');
  const [sending, setSending] = useState(false);
  const [emailPreference, setEmailPreference] = useState(null);
  const [emailPreferenceBusy, setEmailPreferenceBusy] = useState(false);
  const [emailPreferenceError, setEmailPreferenceError] = useState('');

  const filteredItems = items.filter((notif) => {
    const query = searchQuery.trim().toLowerCase();
    if (!query) return true;
    return [notif.title, notif.message, notif.type, notif.link]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
      .includes(query);
  });

  const loadNotifications = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const params = new URLSearchParams({
        unread_only: String(unreadOnly),
        limit: '100',
      });
      const data = expectNotificationList(
        await api.get(`${demoMode ? '/demo/notifications' : '/notifications'}?${params.toString()}`),
        demoMode ? '/demo/notifications' : '/notifications',
      );
      setItems(data.notifications);
      setUnreadCount(data.unread_count);
      setTotalCount(data.total);
    } catch (err) {
      console.error('Error loading notifications page:', err);
      setError(err.message || 'Unable to load notifications.');
    } finally {
      setLoading(false);
    }
  }, [api, unreadOnly, demoMode]);

  useEffect(() => {
    loadNotifications();
  }, [loadNotifications]);
  useBusinessDataRefresh(loadNotifications, ['notifications', 'communications', 'followups', 'deals', 'proposals', 'assignments', 'dashboard']);

  useEffect(() => {
    if (demoMode) return;
    let active = true;
    api.get('/notifications/email-preference')
      .then((result) => {
        if (!result || typeof result.enabled !== 'boolean') throw new Error('Email preference response was invalid.');
        if (active) { setEmailPreference(result.enabled); setEmailPreferenceError(''); }
      })
      .catch(() => { if (active) setEmailPreferenceError('Your email notification preference could not be loaded. Refresh and try again; contact an administrator if the problem continues.'); });
    return () => { active = false; };
  }, [api, demoMode]);

  const updateEmailPreference = async (enabled) => {
    setEmailPreferenceBusy(true);
    setEmailPreferenceError('');
    try {
      const result = await api.put('/notifications/email-preference', { enabled });
      if (result?.enabled !== enabled) throw new Error('The server did not confirm this preference.');
      setEmailPreference(enabled);
    } catch (requestError) {
      setEmailPreferenceError(requestError?.message || 'Email preference could not be saved.');
    } finally { setEmailPreferenceBusy(false); }
  };

  useEffect(() => {
    if (!isAdmin || !demoMode) {
      setDirectoryUsers([]);
      setDirectoryUsersError('');
      return;
    }
    setDirectoryUsersError('');
    api
      .get(demoMode ? '/demo/users' : '/users')
      .then((data) => {
        const path = demoMode ? '/demo/users' : '/users';
        setDirectoryUsers(expectArrayResponse(data, path));
      })
      .catch((err) => {
        console.error('Error loading notification recipients:', err);
        setDirectoryUsersError(err.message || 'Unable to load notification recipients.');
      });
  }, [api, isAdmin, demoMode]);

  const handleMarkRead = async (notifId) => {
    setError('');
    try {
      await api.patch(demoMode ? `/demo/notifications/${notifId}/read` : `/notifications/${notifId}/read`);
      setItems((prev) =>
        unreadOnly
          ? prev.filter((item) => item.id !== notifId)
          : prev.map((item) =>
              item.id === notifId ? { ...item, is_read: true } : item
            )
      );
      setUnreadCount((prev) => Math.max(0, prev - 1));
      if (typeof onNotificationsSynced === 'function') {
        await onNotificationsSynced();
      }
    } catch (err) {
      console.error('Error marking notification as read:', err);
      setError(err.message || 'Could not mark notification as read.');
    }
  };

  const handleMarkAllRead = async () => {
    setError('');
    setSuccess('');
    try {
      if (demoMode) throw new Error('Bulk notification updates are unavailable in the local demo.');
      const res = await api.post('/notifications/read-all');
      setItems((prev) =>
        unreadOnly ? [] : prev.map((item) => ({ ...item, is_read: true }))
      );
      setUnreadCount(0);
      setSuccess(
        res?.marked_read !== undefined
          ? `Marked ${res.marked_read} notification(s) as read.`
          : 'All notifications marked as read.'
      );
      if (typeof onNotificationsSynced === 'function') {
        await onNotificationsSynced();
      }
    } catch (err) {
      console.error('Error marking all notifications as read:', err);
      setError(err.message || 'Could not mark all notifications as read.');
    }
  };

  const handleSendNotification = async (event) => {
    event.preventDefault();
    if (!isAdmin) return;

    setSending(true);
    setError('');
    setSuccess('');

    const payload = {
      title: title.trim(),
      message: message.trim(),
      type: notifType,
      user_id: targetUserId || null,
      link: linkUrl.trim() || null,
    };

    try {
      await api.post(demoMode ? '/demo/notifications' : '/notifications', payload);
      setTitle('');
      setMessage('');
      setNotifType('info');
      setTargetUserId('');
      setLinkUrl('');
      setSuccess(
        payload.user_id
          ? 'Targeted notification sent.'
          : 'System broadcast notification published.'
      );
      await loadNotifications();
      if (typeof onNotificationsSynced === 'function') {
        await onNotificationsSynced();
      }
    } catch (err) {
      console.error('Error creating notification:', err);
      setError(err.message || 'Unable to send notification.');
    } finally {
      setSending(false);
    }
  };

  return (
    <div className={`scheduler-layout notifications-page${demoMode ? ' with-composer' : ''}`}>
      {demoMode && <aside className="panel" aria-label="Broadcast Composer">
        <div className="panel-header">
          <h3 className="panel-title">Broadcast Notification</h3>
          <span className="badge badge-info">{demoMode ? 'Admin Only · Local Demo' : 'Admin Only'}</span>
        </div>

        {!isAdmin ? (
          <div className="error-banner" role="alert">
            <span>
              Viewer Access: Administrator privileges are required to publish manual or
              broadcast notifications.
            </span>
          </div>
        ) : (
          <form onSubmit={handleSendNotification}>
            <div className="form-group">
              <label htmlFor="notifTitle">Title *</label>
              <input
                id="notifTitle"
                type="text"
                placeholder="e.g. Scheduled Maintenance Notice"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                required
              />
            </div>

            <div className="form-group">
              <label htmlFor="notifMessage">Message *</label>
              <textarea
                id="notifMessage"
                placeholder="Write the notification details..."
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                required
              />
            </div>

            <div className="form-group">
              <label htmlFor="notifType">Severity / Type</label>
              <select
                id="notifType"
                value={notifType}
                onChange={(e) => setNotifType(e.target.value)}
              >
                <option value="info">info</option>
                <option value="success">success</option>
                <option value="warning">warning</option>
                <option value="high_priority">high_priority</option>
              </select>
            </div>

            <div className="form-group">
              <label htmlFor="notifTargetUser">Recipient</label>
              <select
                id="notifTargetUser"
                value={targetUserId}
                onChange={(e) => setTargetUserId(e.target.value)}
              >
                <option value="">All Users (System Broadcast)</option>
                {directoryUsers.map((user) => (
                  <option key={user.id} value={user.id}>
                    {user.full_name ? `${user.full_name} (${user.email})` : user.email}
                  </option>
                ))}
              </select>
              {directoryUsersError && (
                <p className="error-text" role="alert">
                  {directoryUsersError} Previously loaded recipients are retained if available.
                </p>
              )}
            </div>

            <div className="form-group">
              <label htmlFor="notifLink">Reference Link (Optional)</label>
              <input
                id="notifLink"
                type="url"
                placeholder="https://example.com/project/123"
                value={linkUrl}
                onChange={(e) => setLinkUrl(e.target.value)}
              />
            </div>

            <button type="submit" className="submit-btn" disabled={sending}>
              {sending ? 'Sending...' : 'Publish Notification'}
            </button>
          </form>
        )}
      </aside>}

      <section className="panel" aria-label="Notifications Feed">
        <div className="panel-header">
          <h3 className="panel-title">
            Notifications Center
            <span className="count-badge">{unreadCount} unread</span>
          </h3>

          <div className="schedule-card-actions">
            <button
              type="button"
              className={`secondary-btn ${!unreadOnly ? 'active' : ''}`}
              aria-pressed={!unreadOnly}
              onClick={() => setUnreadOnly(false)}
            >
              All ({totalCount})
            </button>
            <button
              type="button"
              className={`secondary-btn ${unreadOnly ? 'active' : ''}`}
              aria-pressed={unreadOnly}
              onClick={() => setUnreadOnly(true)}
            >
              Unread Only
            </button>
            {!demoMode && unreadCount > 0 && (
              <button
                type="button"
                className="primary-btn"
                onClick={handleMarkAllRead}
                disabled={loading}
              >
                Mark All Read
              </button>
            )}
            <button
              type="button"
              className="secondary-btn"
              onClick={loadNotifications}
              disabled={loading}
            >
              {loading ? 'Refreshing...' : 'Refresh'}
            </button>
          </div>
        </div>

        {!demoMode && <div className="notification-email-preference">
          <label htmlFor="internal-email-notifications"><strong>Email notifications</strong></label>
          <p className="muted-text">Opt in to internal assignment, reminder, follow-up, escalation, proposal and deal updates. Delivery requires organization policy and configured provider approval. Provider acceptance does not confirm inbox delivery.</p>
          {emailPreferenceError ? <p className="muted-text" role="status">{emailPreferenceError}</p> : emailPreference === null ? <p className="muted-text" role="status">Loading email preferences...</p> : <input
            id="internal-email-notifications"
            type="checkbox"
            checked={emailPreference}
            disabled={emailPreferenceBusy}
            onChange={(event) => updateEmailPreference(event.target.checked)}
          />}
        </div>}

        <StatusBanner
          type="error"
          message={error ? `${error}${items.length ? ' Previously loaded notifications are retained and may be stale.' : ''}` : ''}
        />
        <StatusBanner type="success" message={success} onDismiss={() => setSuccess('')} />

        <p className="muted-text notification-data-note">
          {demoMode
            ? 'Local demo notifications use synthetic identities and process-local memory; they are discarded when the demo stops. Search filters the loaded notifications.'
            : 'Hosted notifications are generated by audited application events and are visible only to their intended recipients. Read receipts are persistent. Search filters the current page; refresh to load the latest notifications.'}
        </p>
        <div className="notification-search-row">
          <div className="form-group">
            <label htmlFor="notificationSearch">Search notifications</label>
            <input
              id="notificationSearch"
              type="search"
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              placeholder="Search title, message, type, or link..."
            />
          </div>
          <span className="muted-text notification-result-count" aria-live="polite">
            Showing {filteredItems.length} of {items.length} loaded · {totalCount} total
          </span>
        </div>

        {loading && items.length === 0 ? (
          <LoadingState message="Loading notifications..." />
        ) : error && items.length === 0 ? (
          <button type="button" className="secondary-btn" onClick={loadNotifications} disabled={loading}>
            {loading ? 'Retrying...' : 'Retry notifications'}
          </button>
        ) : items.length === 0 ? (
          <EmptyState
            message={
              unreadOnly
                ? 'You have no unread notifications.'
                : 'No notifications available yet.'
            }
          />
        ) : filteredItems.length === 0 ? (
          <EmptyState
            message="No notifications match your search."
            actionLabel="Clear Search"
            onAction={() => setSearchQuery('')}
          />
        ) : (
          <div className="schedule-cards">
            {filteredItems.map((notif) => {
              const typeClass = TYPE_BADGE_MAP[notif.type] || 'badge-neutral';
              const isBroadcast = !notif.user_id;
              return (
                <article
                  key={notif.id}
                  className={`schedule-card notification-card ${!notif.is_read ? 'unread' : ''}`}
                >
                  <div className="panel-header" style={{ marginBottom: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <strong className="notification-title">{notif.title}</strong>
                      <span className={`badge ${typeClass}`}>{(notif.type || 'info').replace('_', ' ')}</span>
                      <span className="badge badge-neutral">
                        {isBroadcast ? 'System Broadcast' : 'Personal'}
                      </span>
                      <span className={`badge ${notif.is_read ? 'badge-neutral' : 'badge-info'}`}>
                        {notif.is_read ? 'Read' : 'Unread'}
                      </span>
                      {notif.email_delivery_status && notif.email_delivery_status !== 'not_requested' && <span className="badge badge-neutral">Email: {notif.email_delivery_status.replaceAll('_', ' ')}</span>}
                    </div>

                    {!notif.is_read && (
                      <button
                        type="button"
                        className="secondary-btn"
                        onClick={() => handleMarkRead(notif.id)}
                      >
                        Mark as read
                      </button>
                    )}
                  </div>

                  <p className="muted-text" style={{ color: 'var(--text-secondary)' }}>
                    {notif.message}
                  </p>

                  <div className="card-footer" style={{ paddingTop: 8 }}>
                    <span className="muted-text" style={{ fontSize: '0.78rem' }}>
                      <time dateTime={notif.created_at || undefined}>
                        {formatTimestamp(notif.created_at)}
                      </time>
                    </span>
                    {notif.link && /^https?:\/\//i.test(notif.link) && (
                      <a
                        href={notif.link}
                        target="_blank"
                        rel="noreferrer"
                        className="link-btn"
                      >
                        Open Reference ↗
                      </a>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
