import React from 'react';

export default function StatCard({ title, value, change, isPercent = false, icon: Icon, accentColor }) {
  const isPositive = typeof change === 'number' ? change >= 0 : parseFloat(change) >= 0;
  const displayChange = typeof change === 'number' 
    ? `${isPositive ? '+' : ''}${change.toFixed(2)}${isPercent ? '%' : ''}` 
    : change;

  const cardStyle = accentColor ? { '--card-accent': accentColor } : {};

  return (
    <div className="glass-panel stat-card" style={cardStyle}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
        <div>
          <div className="stat-title">{title}</div>
          <div className="stat-value">{value}</div>
        </div>
        {Icon && (
          <div style={{ 
            padding: '8px', 
            borderRadius: '8px', 
            background: 'rgba(255, 255, 255, 0.03)',
            color: accentColor || 'var(--color-purple)'
          }}>
            <Icon size={20} />
          </div>
        )}
      </div>
      {change !== undefined && (
        <div className={`stat-change ${isPositive ? 'glow-text-green' : 'glow-text-red'}`}>
          <span>{displayChange}</span>
          <span style={{ color: 'var(--text-muted)', fontWeight: '400' }}>vs initial</span>
        </div>
      )}
    </div>
  );
}
