export function formatInrCrores(amount: number): string {
  const cr = amount / 1e7;
  if (Math.abs(cr) >= 0.01) {
    return `₹${cr.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} Cr`;
  }
  const lakhs = amount / 1e5;
  if (Math.abs(lakhs) >= 0.01) {
    return `₹${lakhs.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} L`;
  }
  return `₹${amount.toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
}

export function formatInr(amount: number, decimals = 0): string {
  return `₹${amount.toLocaleString("en-IN", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })}`;
}

export function formatCompact(n: number): string {
  return n.toLocaleString("en-IN");
}

export function parseSpecsSafe(
  raw: string | Record<string, unknown> | null | undefined
): Record<string, unknown> {
  if (!raw) return {};
  if (typeof raw === "object") return raw;
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? parsed
      : {};
  } catch {
    return {};
  }
}

export function classMeta(trafficClass: string) {
  if (trafficClass === "Friendly_AI_Agent") {
    return {
      label: "Friendly AI Agent",
      short: "AI Agent",
      color: "#6B61B8",
      softFill: "#DCD9F5",
      bg: "bg-lavender/75",
      text: "text-lavenderInk",
      border: "border-lavenderInk/15",
      dot: "bg-[#6B61B8]",
    };
  }
  if (trafficClass === "Hostile_Scraper") {
    return {
      label: "Hostile Scraper",
      short: "Scraper",
      color: "#B46B49",
      softFill: "#F2E6D9",
      bg: "bg-sand",
      text: "text-sandInk",
      border: "border-sandInk/15",
      dot: "bg-[#B46B49]",
    };
  }
  return {
    label: "Human Shopper",
    short: "Human",
    color: "#477D69",
    softFill: "#E8EFE9",
    bg: "bg-mist",
    text: "text-sageDeep",
    border: "border-sage/20",
    dot: "bg-sage",
  };
}
