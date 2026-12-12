import React, { useState, useEffect } from 'react';
import { X, Save, RefreshCw, AlertTriangle } from 'lucide-react';

export default function SettingsPanel({ isOpen, onClose, currentConfig, onSave, onReset }) {
  const [groqKey, setGroqKey] = useState('');
  const [symbols, setSymbols] = useState('');
  const [interval, setInterval] = useState(5);
  const [risk, setRisk] = useState('Moderate');
  const [balance, setBalance] = useState(100000);
  const [liveTrading, setLiveTrading] = useState(false);
  const [alpacaKey, setAlpacaKey] = useState('');
  const [alpacaSecret, setAlpacaSecret] = useState('');
  const [stopLoss, setStopLoss] = useState(0.02);
  const [takeProfit, setTakeProfit] = useState(0.05);
  const [gatedByBacktest, setGatedByBacktest] = useState(true);

  const [saving, setSaving] = useState(false);
  const [resetting, setResetting] = useState(false);

  useEffect(() => {
    if (currentConfig) {
      setSymbols(currentConfig.trading_symbols?.join(', ') || '');
      setInterval(currentConfig.trading_interval || 5);
      setRisk(currentConfig.risk_tolerance || 'Moderate');
      setBalance(currentConfig.initial_balance || 100000);
      setLiveTrading(currentConfig.live_trading || false);
      setStopLoss(currentConfig.stop_loss_pct || 0.02);
      setTakeProfit(currentConfig.take_profit_pct || 0.05);
      setGatedByBacktest(currentConfig.gated_by_backtest !== undefined ? currentConfig.gated_by_backtest : true);
    }
  }, [currentConfig, isOpen]);

  if (!isOpen) return null;

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSaving(true);
    
    const parsedSymbols = symbols
      .split(',')
      .map(s => s.trim().toUpperCase())
      .filter(s => s.length > 0);

    const payload = {
      groq_api_key: groqKey || null, // Only send if set
      trading_symbols: parsedSymbols,
      trading_interval: parseInt(interval),
      risk_tolerance: risk,
      initial_balance: parseFloat(balance),
      live_trading: liveTrading,
      alpaca_api_key: alpacaKey || null,
      alpaca_api_secret: alpacaSecret || null,
      stop_loss_pct: parseFloat(stopLoss),
      take_profit_pct: parseFloat(takeProfit),
      gated_by_backtest: gatedByBacktest
    };

    await onSave(payload);
    setSaving(false);
    onClose();
  };

  const handleResetClick = async () => {
    if (window.confirm("WARNING: This will wipe all paper-trading positions, cash balance, order history, and AI logs. Are you sure?")) {
      setResetting(true);
      await onReset();
      setResetting(false);
      onClose();
    }
  };

  return (
    <div className="modal-overlay">
      <div className="glass-panel modal-content">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px' }}>
          <h2 style={{ margin: 0 }}>Trading Engine Configurations</h2>
          <button className="btn btn-secondary" style={{ padding: '6px', borderRadius: '50%' }} onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
          
          <div className="form-group">
            <label>Groq API Key</label>
            <input 
              type="password" 
              placeholder="Enter Groq API Key (leaves unchanged if empty)"
              value={groqKey}
              onChange={(e) => setGroqKey(e.target.value)}
            />
            <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>
              Note: If left blank, the bot runs on a deterministic RSI/MACD strategy.
            </span>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>
            <div className="form-group">
              <label>Trading Asset Symbols (CSV)</label>
              <input 
                type="text" 
                required
                placeholder="AAPL, MSFT, BTC-USD"
                value={symbols}
                onChange={(e) => setSymbols(e.target.value)}
              />
            </div>
            <div className="form-group">
              <label>Risk Tolerance Profile</label>
              <select value={risk} onChange={(e) => setRisk(e.target.value)}>
                <option value="Conservative">Conservative</option>
                <option value="Moderate">Moderate</option>
                <option value="Aggressive">Aggressive</option>
              </select>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: '12px' }}>
            <div className="form-group">
              <label>Loop Interval (min)</label>
              <input 
                type="number" 
                required
                min="1" 
                max="60"
                value={interval}
                onChange={(e) => setInterval(e.target.value)}
              />
            </div>
            <div className="form-group">
              <label>Stop Loss Limit (%)</label>
              <input 
                type="number" 
                required
                step="0.005"
                min="0.005"
                max="0.20"
                value={stopLoss}
                onChange={(e) => setStopLoss(e.target.value)}
              />
            </div>
            <div className="form-group">
              <label>Take Profit Limit (%)</label>
              <input 
                type="number" 
                required
                step="0.01"
                min="0.01"
                max="1.0"
                value={takeProfit}
                onChange={(e) => setTakeProfit(e.target.value)}
              />
            </div>
          </div>

          <div className="form-group">
            <label>Initial Paper Balance ($)</label>
            <input 
              type="number" 
              required
              min="100"
              value={balance}
              onChange={(e) => setBalance(e.target.value)}
            />
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <input 
              type="checkbox" 
              id="gatedByBacktest" 
              checked={gatedByBacktest}
              onChange={(e) => setGatedByBacktest(e.target.checked)}
              style={{ width: '16px', height: '16px', cursor: 'pointer' }}
            />
            <label htmlFor="gatedByBacktest" style={{ cursor: 'pointer', fontSize: '13px' }}>Enforce Safety Gate (requires pass metrics in past backtest runs to start bot)</label>
          </div>

          <div style={{ 
            border: '1px solid rgba(245, 158, 11, 0.2)', 
            background: 'rgba(245, 158, 11, 0.05)', 
            borderRadius: '10px', 
            padding: '16px',
            display: 'flex',
            flexDirection: 'column',
            gap: '10px'
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <AlertTriangle size={18} style={{ color: 'var(--color-yellow)' }} />
              <strong style={{ color: 'var(--color-yellow)', fontSize: '14px' }}>Brokerage Execution (Alpaca API)</strong>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <input 
                type="checkbox" 
                id="liveTrading" 
                checked={liveTrading}
                onChange={(e) => setLiveTrading(e.target.checked)}
                style={{ width: '16px', height: '16px', cursor: 'pointer' }}
              />
              <label htmlFor="liveTrading" style={{ cursor: 'pointer', fontWeight: 'bold' }}>Enable Real Brokerage Trading</label>
            </div>
            {liveTrading && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', marginTop: '8px' }}>
                <div className="form-group" style={{ margin: 0 }}>
                  <label>Alpaca API Key ID</label>
                  <input 
                    type="text" 
                    placeholder="Alpaca Key ID"
                    value={alpacaKey} 
                    onChange={(e) => setAlpacaKey(e.target.value)} 
                  />
                </div>
                <div className="form-group" style={{ margin: 0 }}>
                  <label>Alpaca API Secret Key</label>
                  <input 
                    type="password" 
                    placeholder="Alpaca Secret Key"
                    value={alpacaSecret} 
                    onChange={(e) => setAlpacaSecret(e.target.value)} 
                  />
                </div>
              </div>
            )}
          </div>

          <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: '12px', gap: '10px' }}>
            <button 
              type="button" 
              className="btn btn-danger" 
              style={{ display: 'flex', alignItems: 'center', gap: '6px' }}
              onClick={handleResetClick}
              disabled={resetting}
            >
              <RefreshCw size={14} className={resetting ? 'animate-spin' : ''} />
              Reset Simulation
            </button>
            <div style={{ display: 'flex', gap: '10px' }}>
              <button type="button" className="btn btn-secondary" onClick={onClose}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" style={{ display: 'flex', alignItems: 'center', gap: '6px' }} disabled={saving}>
                <Save size={14} />
                {saving ? 'Saving...' : 'Save Settings'}
              </button>
            </div>
          </div>

        </form>
      </div>
    </div>
  );
}
