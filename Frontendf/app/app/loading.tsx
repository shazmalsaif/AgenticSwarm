import React from 'react';

export default function ConsoleLoading() {
  return (
    <div className="app-section" aria-busy="true" aria-label="Loading console view">
      <div className="kpi-grid">
        <div className="panel">
          <div className="skeleton-line" style={{ width: '48%', height: '12px' }} />
          <div className="skeleton-line" style={{ width: '36%', height: '26px', marginTop: '10px' }} />
        </div>
        <div className="panel">
          <div className="skeleton-line" style={{ width: '52%', height: '12px' }} />
          <div className="skeleton-line" style={{ width: '32%', height: '26px', marginTop: '10px' }} />
        </div>
        <div className="panel">
          <div className="skeleton-line" style={{ width: '44%', height: '12px' }} />
          <div className="skeleton-line" style={{ width: '30%', height: '26px', marginTop: '10px' }} />
        </div>
        <div className="panel">
          <div className="skeleton-line" style={{ width: '56%', height: '12px' }} />
          <div className="skeleton-line" style={{ width: '28%', height: '26px', marginTop: '10px' }} />
        </div>
      </div>

      <div className="panel">
        <div className="skeleton-line" style={{ width: '28%', height: '18px' }} />
        <div className="skeleton-line" style={{ width: '100%', height: '38px', marginTop: '16px' }} />
        <div className="skeleton-line" style={{ width: '100%', height: '38px', marginTop: '10px' }} />
        <div className="skeleton-line" style={{ width: '100%', height: '38px', marginTop: '10px' }} />
      </div>
    </div>
  );
}
