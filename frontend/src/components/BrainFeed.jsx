import React, { useState } from 'react';
import { ChevronDown, ChevronUp, Cpu, Activity, MessageSquare } from 'lucide-react';

export default function BrainFeed({ decisions = [] }) {
  const [expandedId, setExpandedId] = useState(null);

  const toggleExpand = (id) => {
    if (expandedId === id) {
      setExpandedId(null);
    } else {
      setExpandedId(id);
    }
  };

  const getDecisionBadge = (decision) => {
    switch (decision) {
      case 'BUY':
        return <span className="badge badge-green">BUY</span>;
      case 'SELL':
        return <span className="badge badge-red">SELL</span>;
      default:
        return <span className="badge badge-yellow">HOLD</span>;
    }
  };

  const formatTime = (isoString) => {
    try {
      const d = new Date(isoString);
      return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    } catch (e) {
      return '';
    }
  };

  return (
    <div className="terminal-container">
      <div className="terminal-header">
        <div className="terminal-dots">
          <div className="dot dot-red" />
          <div className="dot dot-yellow" />
          <div className="dot dot-green" />
        </div>
        <div className="terminal-title" style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <Cpu size={12} className="pulse-indicator" style={{ color: 'var(--color-green)' }} />
          <span>AI DECISION ENGINE BRAIN FEED</span>
        </div>
        <div style={{ width: '48px' }} />
      </div>
      <div className="terminal-body">
        {decisions.length === 0 ? (
          <div style={{ color: 'var(--text-muted)', textAlign: 'center', marginTop: '100px' }}>
            No decisions logged yet. The AI Engine starts thinking when the bot is running.
          </div>
        ) : (
          decisions.map((dec) => {
            const isExpanded = expandedId === dec.id;
            const timeStr = formatTime(dec.timestamp);
            
            return (
              <div 
                key={dec.id} 
                className="terminal-line" 
                style={{ 
                  cursor: 'pointer', 
                  background: isExpanded ? 'rgba(255,255,255,0.02)' : 'transparent',
                  padding: '8px',
                  borderRadius: '6px',
                  marginBottom: '8px',
                  borderLeftColor: dec.decision === 'BUY' ? 'var(--color-green)' : dec.decision === 'SELL' ? 'var(--color-red)' : 'var(--color-yellow)'
                }}
                onClick={() => toggleExpand(dec.id)}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <span className="terminal-time">[{timeStr}]</span>
                    <span style={{ fontWeight: 'bold', color: '#a78bfa' }}>{dec.symbol}</span>
                    {getDecisionBadge(dec.decision)}
                    <span style={{ color: 'var(--text-muted)', fontSize: '11px' }}>
                      Conf: {(dec.confidence * 100).toFixed(0)}% | Sent: {dec.sentiment_score >= 0 ? '+' : ''}{dec.sentiment_score.toFixed(2)}
                    </span>
                  </div>
                  <div style={{ color: 'var(--text-muted)' }}>
                    {isExpanded ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
                  </div>
                </div>
                
                {isExpanded && (
                  <div style={{ 
                    marginTop: '12px', 
                    paddingTop: '8px', 
                    borderTop: '1px solid rgba(255,255,255,0.05)',
                    color: 'var(--text-primary)',
                    fontFamily: 'inherit',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '12px'
                  }}>
                    {/* Risk Manager Veto Alert */}
                    {dec.risk_status === 'REJECTED' && (
                      <div style={{
                        background: 'rgba(239, 68, 68, 0.1)',
                        border: '1px solid rgba(239, 68, 68, 0.3)',
                        borderRadius: '6px',
                        padding: '10px',
                        color: 'var(--color-red)',
                        fontSize: '12px',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: '2px'
                      }}>
                        <strong>⚠️ RISK MANAGER VETO</strong>
                        <span>Reason: {dec.veto_reason || 'Trade blocked by deterministic safety filters.'}</span>
                      </div>
                    )}

                    {/* Technical signals breakdown */}
                    <div style={{ 
                      display: 'grid', 
                      gridTemplateColumns: 'repeat(3, 1fr)', 
                      gap: '8px', 
                      fontSize: '11px',
                      background: 'rgba(0,0,0,0.3)',
                      padding: '8px',
                      borderRadius: '4px',
                      color: 'var(--text-secondary)'
                    }}>
                      <div>Price: <span style={{ color: 'white' }}>${dec.technical_data?.price?.toFixed(2) || '0.00'}</span></div>
                      <div>RSI (14): <span style={{ 
                        color: dec.technical_data?.rsi < 30 ? 'var(--color-green)' : dec.technical_data?.rsi > 70 ? 'var(--color-red)' : 'white'
                      }}>{dec.technical_data?.rsi?.toFixed(1) || '50.0'}</span></div>
                      <div>MACD: <span style={{ color: 'white' }}>{dec.technical_data?.macd?.toFixed(4) || '0.00'}</span></div>
                      <div>MACD Sig: <span style={{ color: 'white' }}>{dec.technical_data?.macd_signal?.toFixed(4) || '0.00'}</span></div>
                      <div>EMA (20): <span style={{ color: 'white' }}>${dec.technical_data?.sma_20?.toFixed(2) || '0.00'}</span></div>
                      <div>Range 24h: <span style={{ color: 'white' }}>${dec.technical_data?.low_24h?.toFixed(2) || '0.00'} - ${dec.technical_data?.high_24h?.toFixed(2) || '0.00'}</span></div>
                    </div>

                    {/* Agent Stages Trace */}
                    {dec.agent_trace && dec.agent_trace.stages && (
                      <div style={{
                        background: 'rgba(255, 255, 255, 0.02)',
                        padding: '12px',
                        borderRadius: '8px',
                        border: '1px solid rgba(255,255,255,0.05)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: '8px'
                      }}>
                        <div style={{ 
                          fontSize: '10px', 
                          color: 'var(--text-muted)', 
                          fontWeight: 'bold', 
                          display: 'flex', 
                          alignItems: 'center', 
                          gap: '6px',
                          letterSpacing: '0.5px'
                        }}>
                          <Cpu size={12} />
                          <span>PIPELINE AGENT TRACE ({dec.agent_trace.workflow?.toUpperCase()})</span>
                        </div>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                          {dec.agent_trace.stages.map((stage, idx) => {
                            const isVeto = stage.status === 'REJECTED' || stage.status === 'REJECTED_BY_RISK';
                            const isWarning = stage.status === 'WARN' || stage.status === 'RESIZED' || stage.status === 'PENDING';
                            const indicatorColor = isVeto ? 'var(--color-red)' : isWarning ? 'var(--color-yellow)' : 'var(--color-green)';
                            return (
                              <div key={idx} style={{ display: 'flex', alignItems: 'flex-start', gap: '8px', fontSize: '11px' }}>
                                <div style={{ 
                                  width: '6px', 
                                  height: '6px', 
                                  borderRadius: '50%', 
                                  background: indicatorColor, 
                                  marginTop: '5px',
                                  boxShadow: `0 0 5px 1px ${indicatorColor}`,
                                  flexShrink: 0
                                }} />
                                <div style={{ flex: 1, fontFamily: 'monospace', lineHeight: '1.4' }}>
                                  <strong style={{ color: '#c084fc' }}>{stage.agent}:</strong>{' '}
                                  <span style={{ color: 'var(--text-secondary)' }}>{stage.summary}</span>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                    
                    {/* Reasoning explanation */}
                    <div style={{ display: 'flex', gap: '8px', alignItems: 'flex-start' }}>
                      <MessageSquare size={16} style={{ color: 'var(--color-purple)', flexShrink: 0, marginTop: '2px' }} />
                      <div style={{ fontSize: '13px', lineHeight: '1.5', color: '#cbd5e1' }}>
                        <strong>Reasoning:</strong> {dec.reasoning}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
