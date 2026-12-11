import React from 'react';

/**
 * Dismissible alert/status banner reusing existing ScrapeScout banner styles.
 */
export function StatusBanner({ type = 'info', message, onDismiss, dismissLabel }) {
  if (!message) {
    return null;
  }

  const isError = type === 'error';
  const className = isError ? 'error-banner' : 'success-banner';
  const role = isError ? 'alert' : 'status';
  const label = dismissLabel || (isError ? 'Dismiss error' : 'Dismiss message');

  return (
    <div className={className} role={role}>
      <span>{message}</span>
      {typeof onDismiss === 'function' && (
        <button type="button" onClick={onDismiss} aria-label={label}>
          ×
        </button>
      )}
    </div>
  );
}

/**
 * Standard loading state block for panels and sections.
 */
export function LoadingState({ message = 'Loading...' }) {
  return (
    <p className="empty-state" aria-live="polite">
      {message}
    </p>
  );
}

/**
 * Standard empty state block with an optional recovery or creation action.
 */
export function EmptyState({ message, actionLabel, onAction }) {
  return (
    <div className="empty-state">
      <p>{message}</p>
      {actionLabel && typeof onAction === 'function' && (
        <button
          type="button"
          className="secondary-btn"
          style={{ marginTop: 12 }}
          onClick={onAction}
        >
          {actionLabel}
        </button>
      )}
    </div>
  );
}
