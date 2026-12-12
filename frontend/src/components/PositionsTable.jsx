import React from 'react';
import { TrendingUp, TrendingDown } from 'lucide-react';

export default function PositionsTable({ positions = [] }) {
  return (
    <div className="table-container">
      {positions.length === 0 ? (
        <div style={{ padding: '24px', textAlign: 'center', color: 'var(--text-muted)' }}>
          No active positions held. The AI is waiting for trade entry signals.
        </div>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Asset</th>
              <th>Shares</th>
              <th>Avg Cost</th>
              <th>Current Price</th>
              <th>Market Value</th>
              <th>Unrealized P&L</th>
            </tr>
          </thead>
          <tbody>
            {positions.map((pos) => {
              const isProfit = pos.pnl >= 0;
              return (
                <tr key={pos.symbol}>
                  <td style={{ fontWeight: 'bold', color: 'white' }}>{pos.symbol}</td>
                  <td>{pos.shares.toLocaleString(undefined, { maximumFractionDigits: 4 })}</td>
                  <td>${pos.average_cost.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</td>
                  <td>${pos.current_price.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</td>
                  <td style={{ fontWeight: '500' }}>
                    ${pos.market_value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </td>
                  <td className={isProfit ? 'glow-text-green' : 'glow-text-red'} style={{ fontWeight: '600' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                      {isProfit ? <TrendingUp size={14} /> : <TrendingDown size={14} />}
                      <span>
                        {isProfit ? '+' : ''}${pos.pnl.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                      </span>
                      <span style={{ fontSize: '12px', opacity: 0.85 }}>
                        ({isProfit ? '+' : ''}{pos.pnl_pct.toFixed(2)}%)
                      </span>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
