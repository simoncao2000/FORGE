import type { SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement>;

const base: IconProps = {
  width: 16,
  height: 16,
  viewBox: "0 0 16 16",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.5,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": true,
};

export function OverviewIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <rect x="2" y="2" width="12" height="12" rx="2" />
      <line x1="5" y1="6" x2="11" y2="6" />
      <line x1="5" y1="9.5" x2="9" y2="9.5" />
    </svg>
  );
}

export function ActivityIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <line x1="4" y1="2.5" x2="4" y2="13.5" />
      <circle cx="4" cy="5" r="1.5" fill="currentColor" stroke="none" />
      <circle cx="4" cy="10.5" r="1.5" fill="currentColor" stroke="none" />
      <line x1="7.5" y1="5" x2="13.5" y2="5" />
      <line x1="7.5" y1="10.5" x2="12" y2="10.5" />
    </svg>
  );
}

export function SkillMapIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <circle cx="3.5" cy="8" r="1.8" />
      <circle cx="12.5" cy="4" r="1.8" />
      <circle cx="12.5" cy="12" r="1.8" />
      <path d="M5.3 7.3L10.7 4.7M5.3 8.7L10.7 11.3" />
    </svg>
  );
}

export function MasteryIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <line x1="2.5" y1="12.5" x2="13.5" y2="12.5" />
      <line x1="2.5" y1="8" x2="10.5" y2="8" />
      <line x1="2.5" y1="3.5" x2="7.5" y2="3.5" />
    </svg>
  );
}

export function ReviewsIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <rect x="2" y="3" width="12" height="11" rx="1.8" />
      <line x1="2" y1="6.5" x2="14" y2="6.5" />
      <line x1="5.5" y1="1.8" x2="5.5" y2="4.2" />
      <line x1="10.5" y1="1.8" x2="10.5" y2="4.2" />
    </svg>
  );
}

export function ProjectsIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <path d="M2 4.5C2 3.7 2.7 3 3.5 3h3l1.3 1.5H12.5c.8 0 1.5.7 1.5 1.5v5.5c0 .8-.7 1.5-1.5 1.5h-9C2.7 13 2 12.3 2 11.5V4.5z" />
    </svg>
  );
}

export function EvidenceIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <path d="M4 2h6l3 3v9H4V2z" />
      <path d="M10 2v3h3" />
      <path d="M6.5 9l1.2 1.2L10.5 7.4" />
    </svg>
  );
}

export function SettingsIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <circle cx="8" cy="8" r="2.2" />
      <path d="M8 2v1.5M8 12.5V14M2 8h1.5M12.5 8H14M3.8 3.8l1 1M11.2 11.2l1 1M12.2 3.8l-1 1M4.8 11.2l-1 1" />
    </svg>
  );
}

export function SearchIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <circle cx="7" cy="7" r="4.5" />
      <line x1="10.5" y1="10.5" x2="14" y2="14" />
    </svg>
  );
}

export function SunIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <circle cx="8" cy="8" r="3" />
      <path d="M8 1.5v1.3M8 13.2v1.3M1.5 8h1.3M13.2 8h1.3M3.4 3.4l.9.9M11.7 11.7l.9.9M12.6 3.4l-.9.9M4.3 11.7l-.9.9" />
    </svg>
  );
}

export function MoonIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <path d="M12.8 9.7A5.2 5.2 0 0 1 6.3 3.2a5.5 5.5 0 1 0 6.5 6.5z" />
    </svg>
  );
}

export function MenuIcon(props: IconProps) {
  return (
    <svg {...base} {...props}>
      <line x1="2.5" y1="4.5" x2="13.5" y2="4.5" />
      <line x1="2.5" y1="8" x2="13.5" y2="8" />
      <line x1="2.5" y1="11.5" x2="13.5" y2="11.5" />
    </svg>
  );
}

export function EventGlyph({ type }: { type: string }) {
  const lower = type.toLowerCase();
  if (lower.includes("grade") || lower.includes("run")) {
    return (
      <svg {...base} width={14} height={14}>
        <circle cx="8" cy="8" r="5.5" />
        <path d="M5.6 8.2l1.6 1.6 3.2-3.4" />
      </svg>
    );
  }
  if (lower.includes("skill") || lower.includes("prereq") || lower.includes("exercise")) {
    return (
      <svg {...base} width={14} height={14}>
        <path d="M8 2.5v11M2.5 8h11" />
      </svg>
    );
  }
  if (lower.includes("hint")) {
    return (
      <svg {...base} width={14} height={14}>
        <circle cx="8" cy="8" r="5.5" />
        <line x1="8" y1="5.5" x2="8" y2="8.2" />
        <circle cx="8" cy="10.6" r="0.6" fill="currentColor" stroke="none" />
      </svg>
    );
  }
  if (lower.includes("review")) {
    return (
      <svg {...base} width={14} height={14}>
        <path d="M3.5 8a4.5 4.5 0 1 1 1.3 3.2" />
        <path d="M3.5 4.5v3.5h3.5" />
      </svg>
    );
  }
  return (
    <svg {...base} width={14} height={14}>
      <circle cx="8" cy="8" r="2.2" />
    </svg>
  );
}
