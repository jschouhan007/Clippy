export type ErrorActionKind =
  | "open_diagnostics"
  | "open_notebooks"
  | "use_share_sheet"
  | "retry_cpu"
  | "none";

export interface FriendlyError {
  title: string;
  explanation: string;
  actionLabel?: string;
  actionKind: ErrorActionKind;
}

export function translateError(rawError: string | unknown): FriendlyError {
  const msg = String(rawError instanceof Error ? rawError.message : rawError || "").trim();
  const lower = msg.toLowerCase();

  if (
    lower.includes("failed to fetch") ||
    lower.includes("networkerror") ||
    lower.includes("err_connection") ||
    lower.includes("tunnel unreachable") ||
    lower.includes("tunnel timed out") ||
    lower.includes("502") ||
    lower.includes("530")
  ) {
    return {
      title: "Backend / Tunnel Unreachable",
      explanation:
        "Your Colab or Kaggle GPU tunnel probably stopped or timed out. Re-open the notebook, restart the backend cell, and paste the new Tunnel URL + Token.",
      actionLabel: "Open Diagnostics & Notebooks",
      actionKind: "open_diagnostics",
    };
  }

  if (lower.includes("401") || lower.includes("403") || lower.includes("token rejected")) {
    return {
      title: "Access Token Rejected",
      explanation:
        "The tunnel responded, but the Access Token does not match the running session. Copy the latest token from Cell 5.",
      actionLabel: "Update Token",
      actionKind: "open_diagnostics",
    };
  }

  if (lower.includes("quotaexceeded") || lower.includes("daily api quota")) {
    return {
      title: "YouTube Daily API Quota Reached",
      explanation:
        "YouTube's free daily API allowance (~6 uploads/day) resets at midnight Pacific Time. Use Android Share MP4 to post straight to the YouTube app with zero quota.",
      actionLabel: "Use Share MP4",
      actionKind: "use_share_sheet",
    };
  }

  if (lower.includes("code 69") || lower.includes("h264_nvenc") || lower.includes("libcublas")) {
    return {
      title: "GPU Video Encoder Unavailable",
      explanation:
        "The GPU encoder or CUDA library wasn't ready in this runtime. Retry using the CPU encoder (x264) or verify the GPU runtime is enabled.",
      actionLabel: "Open Diagnostics",
      actionKind: "open_diagnostics",
    };
  }

  if (lower.includes("sign in to confirm") || lower.includes("not a bot")) {
    return {
      title: "YouTube Bot Check Triggered",
      explanation:
        "YouTube blocked the server IP from probing the video directly. Download the video locally and upload the MP4 file, or provide cookies.",
      actionKind: "none",
    };
  }

  if (lower.includes("popup_closed") || lower.includes("popup was blocked")) {
    return {
      title: "Google Sign-In Interrupted",
      explanation:
        "The OAuth popup was closed or blocked by the browser. Allow popups for this site and tap Connect Google again.",
      actionKind: "none",
    };
  }

  return {
    title: "Something Went Wrong",
    explanation: msg || "An unexpected error occurred.",
    actionKind: "none",
  };
}
