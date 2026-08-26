import { useState } from "react";

interface CardProps {
  title: string;
  subtitle?: string;
  badge?: React.ReactNode;
  defaultOpen?: boolean;
  children: React.ReactNode;
}

export function Card({ title, subtitle, badge, defaultOpen = false, children }: CardProps) {
  const [open, setOpen] = useState(defaultOpen);

  return (
    <div className="card">
      <div className="card-header" onClick={() => setOpen(!open)}>
        <div className="card-title-row">
          <h3 className="card-title">{title}</h3>
          {badge}
        </div>
        {subtitle && <p className="card-subtitle">{subtitle}</p>}
        <button className="card-toggle" aria-label={open ? "Collapse" : "Expand"}>
          {open ? "\u25B4" : "\u25BE"}
        </button>
      </div>
      {open && <div className="card-body">{children}</div>}
    </div>
  );
}
