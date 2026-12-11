import React from 'react';

/**
 * Accessible horizontal scroll region for wide data tables.
 * Arrow keys scroll only when the region itself has focus, leaving interactive
 * descendants and screen-reader navigation untouched.
 */
export default function KeyboardScrollableTable({ label, className = 'data-table-wrap', children }) {
  const handleKeyDown = (event) => {
    if (event.target !== event.currentTarget) return;
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;

    const region = event.currentTarget;
    const maxScrollLeft = Math.max(0, region.scrollWidth - region.clientWidth);
    if (maxScrollLeft === 0) return;

    const step = Math.max(64, Math.floor(region.clientWidth * 0.8));
    const direction = event.key === 'ArrowRight' ? 1 : -1;
    const nextScrollLeft = Math.min(maxScrollLeft, Math.max(0, region.scrollLeft + direction * step));
    if (nextScrollLeft === region.scrollLeft) return;

    event.preventDefault();
    region.scrollLeft = nextScrollLeft;
  };

  return (
    <div
      className={className}
      role="region"
      aria-label={label}
      tabIndex={0}
      onKeyDown={handleKeyDown}
    >
      {children}
    </div>
  );
}
