import React from 'react';

const PRIVATE_OR_INTERNAL_KEY = /(^id$|_id$|token|secret|password|credential|service_role)/i;

function labelFor(key) {
  return String(key)
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/^./, (character) => character.toUpperCase());
}

function visibleEntries(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return [];
  return Object.entries(value).filter(([key, item]) => !PRIVATE_OR_INTERNAL_KEY.test(key)
    && !key.startsWith('_') && item !== undefined);
}

function formatPrimitive(value, key) {
  if (value === null || value === '') return 'Not provided';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'number') return String(value);
  const text = String(value);
  if (/(?:_at|_date|deadline|timestamp)$/i.test(key) && Number.isFinite(Date.parse(text))) {
    return new Date(text).toLocaleString();
  }
  return text;
}

function Value({ value, field, depth = 0 }) {
  if (value === null || value === undefined || value === '') return <span className="readable-record-unknown">Not provided</span>;
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="readable-record-unknown">None recorded</span>;
    if (value.every((item) => item === null || ['string', 'number', 'boolean'].includes(typeof item))) {
      return <ul className="readable-record-list">{value.map((item, index) => <li key={`${field}-${index}`}>{formatPrimitive(item, field)}</li>)}</ul>;
    }
    return <ul className="readable-record-nested-list">{value.map((item, index) => <li key={`${field}-${index}`}><ReadableFields value={item} depth={depth + 1} /></li>)}</ul>;
  }
  if (typeof value === 'object') {
    return <ReadableFields value={value} depth={depth + 1} />;
  }
  const formatted = formatPrimitive(value, field);
  if (typeof value === 'string' && /^https?:\/\//i.test(value)) {
    return <a href={value} target="_blank" rel="noreferrer">Open link</a>;
  }
  return <span>{formatted}</span>;
}

function ReadableFields({ value, depth = 0 }) {
  const entries = visibleEntries(value);
  if (!entries.length) return <span className="readable-record-unknown">No additional details are available.</span>;
  if (depth > 0 && depth < 3) {
    return <details className="readable-record-group"><summary>View details</summary><dl>{entries.map(([key, child]) => <Field key={key} name={key} value={child} depth={depth} />)}</dl></details>;
  }
  return <dl>{entries.map(([key, child]) => <Field key={key} name={key} value={child} depth={depth} />)}</dl>;
}

function Field({ name, value, depth }) {
  return <div className="readable-record-field"><dt>{labelFor(name)}</dt><dd><Value value={value} field={name} depth={depth} /></dd></div>;
}

export default function ReadableRecord({ value, className = '' }) {
  if (Array.isArray(value)) {
    return <div className={`readable-record ${className}`.trim()}><Value value={value} field="records" /></div>;
  }
  return <div className={`readable-record ${className}`.trim()}><ReadableFields value={value} /></div>;
}
