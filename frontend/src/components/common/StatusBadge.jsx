import React from 'react';

export default function StatusBadge({ variant = 'neutral', children, title, className = '' }) {
  return (
    <span className={`badge badge-${variant} ${className}`.trim()} title={title}>
      {children}
    </span>
  );
}
