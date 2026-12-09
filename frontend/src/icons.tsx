// Inline SVG icon set + per-tool presentation metadata.
// Author: Kritarth Keshari
import type React from "react";
import type { ToolName, Resolution } from "./types";

type IconProps = { size?: number };
const svg = (size: number, children: React.ReactNode) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none">
    {children}
  </svg>
);
const stroke = {
  stroke: "currentColor",
  strokeWidth: 1.9,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
};

export const SearchIcon = ({ size = 16 }: IconProps) =>
  svg(size, <path d="M11 19a8 8 0 100-16 8 8 0 000 16zM21 21l-4.3-4.3" {...stroke} />);
export const BoxIcon = ({ size = 16 }: IconProps) =>
  svg(size, <path d="M3 7l9-4 9 4-9 4-9-4zM3 7v10l9 4 9-4V7M12 11v10" {...stroke} />);
export const MoneyIcon = ({ size = 16 }: IconProps) =>
  svg(size, <path d="M12 1v22M17 5H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6" {...stroke} />);
export const MailIcon = ({ size = 16 }: IconProps) =>
  svg(size, <path d="M3 7l9 6 9-6M4 5h16a1 1 0 011 1v12a1 1 0 01-1 1H4a1 1 0 01-1-1V6a1 1 0 011-1z" {...stroke} />);
export const ChatIcon = ({ size = 16 }: IconProps) =>
  svg(size, <path d="M20 2H4a2 2 0 00-2 2v18l4-4h14a2 2 0 002-2V4a2 2 0 00-2-2z" {...stroke} />);
export const SwapIcon = ({ size = 24 }: IconProps) =>
  svg(size, <path d="M4 7h13l-3-3M20 17H7l3 3" {...stroke} strokeWidth={2} />);
export const AlertIcon = ({ size = 24 }: IconProps) =>
  svg(size, <path d="M12 8v5M12 16h.01M10.3 3.9L2 18a2 2 0 001.7 3h16.6a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z" {...stroke} strokeWidth={2} />);
export const HaltIcon = ({ size = 24 }: IconProps) =>
  svg(size, <path d="M12 9v4M12 17h.01M12 3l9 16H3L12 3z" {...stroke} strokeWidth={2} />);
export const CheckCircle = ({ size = 54 }: IconProps) =>
  svg(size, <>
    <path d="M12 2a10 10 0 100 20 10 10 0 000-20z" stroke="currentColor" strokeWidth={1.4} opacity={0.25} />
    <path d="M8 12.5l2.5 2.5L16 9.5" {...stroke} strokeWidth={1.8} />
  </>);
export const ReturnIcon = ({ size = 24 }: IconProps) =>
  svg(size, <path d="M9 14L4 9l5-5M4 9h10.5a5.5 5.5 0 010 11H11" {...stroke} strokeWidth={2} />);
export const ArrowIcon = ({ size = 18 }: IconProps) =>
  svg(size, <path d="M5 12h14M13 6l6 6-6 6" {...stroke} strokeWidth={2} />);

export const TOOL_META: Record<
  ToolName,
  { color: string; sub: string; Icon: (p: IconProps) => React.ReactElement }
> = {
  lookup_order: { color: "#38bdf8", sub: "read order", Icon: SearchIcon },
  check_inventory: { color: "#fbbf24", sub: "read stock", Icon: BoxIcon },
  initiate_exchange: { color: "#a78bfa", sub: "writes exchange", Icon: SwapIcon },
  request_return: { color: "#22d3ee", sub: "opens return", Icon: ReturnIcon },
  process_refund: { color: "#fb7185", sub: "moves money", Icon: MoneyIcon },
  notify_customer: { color: "#34d399", sub: "sends email", Icon: MailIcon },
};

export const HERO_META: Record<
  Resolution,
  { badge: string; title: string; Icon: (p: IconProps) => React.ReactElement }
> = {
  exchange: { badge: "Resolved · Exchange", title: "Exchange confirmed", Icon: SwapIcon },
  refund: { badge: "Resolved · Refund", title: "Full refund issued", Icon: MoneyIcon },
  return: { badge: "Resolved · Return", title: "Return opened", Icon: ReturnIcon },
  not_found: { badge: "No action taken", title: "Order not found", Icon: AlertIcon },
  escalated: { badge: "Halted", title: "Escalated to a human", Icon: HaltIcon },
};
