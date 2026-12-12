import React from 'react';
import { AreaChart, Area, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts';

export default function PortfolioChart({ history = [] }) {
  // Format dates for display
  const chartData = history.map(point => {
    try {
      const date = new Date(point.timestamp);
      return {
        ...point,
        formattedTime: date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        formattedDate: date.toLocaleDateString([], { month: 'short', day: 'numeric' })
      };
    } catch (e) {
      return {
        ...point,
        formattedTime: '',
        formattedDate: ''
      };
    }
  });

  const formatYAxis = (tickItem) => {
    return `$${tickItem.toLocaleString()}`;
  };

  const CustomTooltip = ({ active, payload }) => {
    if (active && payload && payload.length) {
      return (
        <div style={{
          background: 'rgba(18, 14, 38, 0.95)',
          border: '1px solid rgba(139, 92, 246, 0.3)',
          borderRadius: '8px',
          padding: '12px',
          boxShadow: '0 4px 20px rgba(0,0,0,0.5)',
          fontFamily: 'inherit'
        }}>
          <p style={{ margin: 0, fontSize: '12px', color: 'var(--text-secondary)' }}>
            {payload[0].payload.formattedDate} {payload[0].payload.formattedTime}
          </p>
          <p style={{ margin: '4px 0 0 0', fontSize: '16px', fontWeight: 'bold', color: 'var(--color-purple)' }}>
            Value: ${payload[0].value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
          </p>
        </div>
      );
    }
    return null;
  };

  return (
    <div style={{ height: '320px', width: '100%' }}>
      {chartData.length === 0 ? (
        <div style={{
          height: '100%',
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          color: 'var(--text-muted)'
        }}>
          Waiting for trading historical snapshot...
        </div>
      ) : (
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={chartData} margin={{ top: 10, right: 10, left: -20, bottom: 0 }}>
            <defs>
              <linearGradient id="colorValue" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor="var(--color-purple)" stopOpacity={0.4}/>
                <stop offset="95%" stopColor="var(--color-purple)" stopOpacity={0.0}/>
              </linearGradient>
            </defs>
            <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.03)" />
            <XAxis 
              dataKey="formattedTime" 
              stroke="var(--text-muted)" 
              fontSize={10} 
              dy={10}
            />
            <YAxis 
              stroke="var(--text-muted)" 
              fontSize={10} 
              dx={-5}
              tickFormatter={formatYAxis} 
              domain={['auto', 'auto']}
            />
            <Tooltip content={<CustomTooltip />} />
            <Area 
              type="monotone" 
              dataKey="total_value" 
              stroke="var(--color-purple)" 
              strokeWidth={2}
              fillOpacity={1} 
              fill="url(#colorValue)" 
            />
          </AreaChart>
        </ResponsiveContainer>
      )}
    </div>
  );
}
