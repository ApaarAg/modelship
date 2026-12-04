interface ModelShipMarkProps {
  className?: string;
}

/**
 * Custom geometric faceted-shard mark for ModelShip (no external assets).
 */
export function ModelShipMark({ className = 'w-5 h-5' }: ModelShipMarkProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className={className}
    >
      <polygon
        points="12,2 21,8.5 16.5,21 7.5,21 3,8.5"
        stroke="rgba(165, 243, 252, 0.72)"
        strokeWidth="1.25"
        fill="rgba(36, 200, 244, 0.10)"
      />
      <polygon
        points="12,2 21,8.5 12,13.2 3,8.5"
        fill="rgba(255, 255, 255, 0.14)"
      />
      <line x1="12" y1="2" x2="12" y2="21" stroke="rgba(165, 243, 252, 0.55)" strokeWidth="1.1" />
      <line x1="3" y1="8.5" x2="21" y2="8.5" stroke="rgba(165, 243, 252, 0.35)" strokeWidth="1" />
    </svg>
  );
}
