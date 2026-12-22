import React, { useState } from "react";
import { ScrollView, StyleSheet, Text, TextInput } from "react-native";
import { Button, ErrorBanner, colors } from "../components/ui";
import { ApiError, changePassword } from "../lib/api";

interface Props {
  baseUrl: string;
  token: string;
  onDone: () => void;
  onAuthError: () => void;
}

export default function ChangePasswordScreen({ baseUrl, token, onDone, onAuthError }: Props) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setError(null);
    if (!current || next.length < 10) {
      setError("Enter your current password and a new password of at least 10 characters.");
      return;
    }
    if (next !== confirm) {
      setError("New passwords do not match.");
      return;
    }
    setBusy(true);
    try {
      await changePassword(baseUrl, token, current, next);
      onDone();
    } catch (e) {
      if (e instanceof ApiError && e.code === "UNAUTHENTICATED") return onAuthError();
      setError(e instanceof ApiError ? e.message : "Could not change password.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <ScrollView contentContainerStyle={st.wrap} keyboardShouldPersistTaps="handled">
      <Text style={st.h1}>Change your password</Text>
      <Text style={st.label}>You must set a new password before continuing.</Text>
      <TextInput style={st.input} value={current} onChangeText={setCurrent} placeholder="Current password" secureTextEntry autoCapitalize="none" />
      <TextInput style={st.input} value={next} onChangeText={setNext} placeholder="New password (min 10 chars)" secureTextEntry autoCapitalize="none" />
      <TextInput style={st.input} value={confirm} onChangeText={setConfirm} placeholder="Confirm new password" secureTextEntry autoCapitalize="none" />
      <ErrorBanner message={error} />
      <Button title={busy ? "Saving..." : "Change password"} onPress={submit} disabled={busy} />
    </ScrollView>
  );
}

const st = StyleSheet.create({
  wrap: { padding: 16, gap: 12 },
  h1: { fontSize: 22, fontWeight: "700", color: colors.text },
  label: { color: colors.muted },
  input: { borderWidth: 1, borderColor: colors.border, borderRadius: 8, padding: 12, backgroundColor: "#fff" },
});
