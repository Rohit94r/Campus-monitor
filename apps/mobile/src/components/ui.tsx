import React from "react";
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from "react-native";
import type { RecognizeStatus } from "../lib/types";
import { statusLabel } from "../lib/format";

export const colors = {
  bg: "#f4f6fa",
  card: "#ffffff",
  text: "#111827",
  muted: "#6b7280",
  primary: "#1d4ed8",
  danger: "#b91c1c",
  ok: "#15803d",
  warn: "#b45309",
  border: "#e5e7eb",
};

export function Button(props: {
  title: string;
  onPress: () => void;
  variant?: "primary" | "secondary" | "danger";
  disabled?: boolean;
  loading?: boolean;
}) {
  const v = props.variant ?? "primary";
  const bg = v === "primary" ? colors.primary : v === "danger" ? colors.danger : "#fff";
  const fg = v === "secondary" ? colors.primary : "#fff";
  return (
    <Pressable
      accessibilityRole="button"
      disabled={props.disabled || props.loading}
      onPress={props.onPress}
      style={[s.btn, { backgroundColor: bg, borderColor: colors.primary, opacity: props.disabled ? 0.5 : 1 }]}
    >
      {props.loading ? <ActivityIndicator color={fg} /> : <Text style={[s.btnText, { color: fg }]}>{props.title}</Text>}
    </Pressable>
  );
}

const BADGE: Record<RecognizeStatus, { bg: string; fg: string }> = {
  identified: { bg: "#dcfce7", fg: colors.ok },
  needs_review: { bg: "#fef3c7", fg: colors.warn },
  unknown: { bg: "#fee2e2", fg: colors.danger },
};

export function StatusBadge({ status }: { status: RecognizeStatus }) {
  const c = BADGE[status];
  return (
    <View style={[s.badge, { backgroundColor: c.bg }]}>
      <Text style={[s.badgeText, { color: c.fg }]}>{statusLabel(status)}</Text>
    </View>
  );
}

export function ErrorBanner({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <View style={s.err} accessibilityRole="alert">
      <Text style={{ color: colors.danger }}>{message}</Text>
    </View>
  );
}

const s = StyleSheet.create({
  btn: { paddingVertical: 14, paddingHorizontal: 18, borderRadius: 10, alignItems: "center", borderWidth: 1 },
  btnText: { fontSize: 16, fontWeight: "600" },
  badge: { alignSelf: "flex-start", paddingVertical: 6, paddingHorizontal: 12, borderRadius: 999 },
  badgeText: { fontWeight: "700", fontSize: 14 },
  err: { backgroundColor: "#fee2e2", padding: 12, borderRadius: 8, marginVertical: 8 },
});
