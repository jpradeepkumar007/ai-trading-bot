import React from 'react';

export default function OrderHistory({ orders = [] }) {
  const getSideBadge = (side, status) => {
    if (status && (status.includes('STOP_LOSS') || status.includes('TAKE_PROFIT'))) {
      return <span className="badge badge-red" style={{ fontSize: '10px' }}>{status.replace('_', ' ')}</span>;
    }
    return side === 'BUY' 
      ? <span className="badge badge-green">BUY</span> 
      : <span className="badge badge-red">SELL</span>;
  };

  const formatDateTime = (isoString) => {
    try {
      const d = new Date(isoString);
      return `${d.toLocaleDateString()} ${d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
    } catch (e) {
      return '';
    }
  };

  return (
    <div className="table-container" style={{ maxHeight: '380px', overflowY: 'auto' }}>
      {orders.length === 0 ? (
        <div style={{ padding: '24px', textAlign: 'center', color: 'var(--text-muted)' }}>
          No trades executed yet.
        </div>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Date/Time</th>
              <th>Asset</th>
              <th>Action</th>
              <th>Quantity</th>
              <th>Execution Price</th>
              <th>Total Cost</th>
            </tr>
          </thead>
          <tbody>
            {orders.map((ord) => {
              const totalCost = ord.qty * ord.price;
              return (
                <tr key={ord.id}>
                  <td style={{ color: 'var(--text-secondary)', fontSize: '13px' }}>
                    {formatDateTime(ord.timestamp)}
                  </td>
                  <td style={{ fontWeight: 'bold', color: 'white' }}>{ord.symbol}</td>
                  <td>{getSideBadge(ord.side, ord.status)}</td>
                  <td>{ord.qty.toLocaleString(undefined, { maximumFractionDigits: 4 })}</td>
                  <td>${ord.price.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</td>
                  <td style={{ fontWeight: '500' }}>
                    ${totalCost.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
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
