import React, { useState } from "react";
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { Button, ErrorBanner, colors } from "../components/ui";
import { isInsecure, normalizeBaseUrl } from "../lib/format";
import { ApiError, login } from "../lib/api";
import type { User } from "../lib/types";

interface Props {
  baseUrl: string;
  user: User | null;
  onLoggedIn: (baseUrl: string, token: string, user: User) => void;
  onLogout: () => void;
}

export default function SettingsScreen({ baseUrl: initialUrl, user, onLoggedIn, onLogout }: Props) {
  const [url, setUrl] = useState(initialUrl);
  const [username, setUsername] = useState(user?.username ?? "");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setError(null);
    const base = normalizeBaseUrl(url);
    if (!base || !username || !password) {
      setError("Server URL, username and password are required.");
      return;
    }
    setBusy(true);
    try {
      const res = await login(base, username.trim(), password);
      setPassword("");
      onLoggedIn(base, res.access_token, res.user);
    } catch (e) {
      setError(e instanceof ApiError ? (e.code === "UNAUTHENTICATED" ? "Invalid username or password." : e.message) : "Login failed.");
    } finally {
      setBusy(false);
    }
  };

  const insecure = isInsecure(normalizeBaseUrl(url));

  return (
    <KeyboardAvoidingView behavior={Platform.OS === "ios" ? "padding" : undefined} style={{ flex: 1 }}>
      <ScrollView contentContainerStyle={st.wrap} keyboardShouldPersistTaps="handled">
        <Text style={st.h1}>Server &amp; sign in</Text>
        {user ? (
          <View style={st.card}>
            <Text style={st.label}>Signed in as</Text>
            <Text style={st.val}>
              {user.username} ({user.role})
            </Text>
            <Button title="Sign out" variant="secondary" onPress={onLogout} />
          </View>
        ) : null}
        <Text style={st.label}>Server URL</Text>
        <TextInput
          style={st.input}
          value={url}
          onChangeText={setUrl}
          placeholder="https://campusface.example.edu"
          autoCapitalize="none"
          autoCorrect={false}
          keyboardType="url"
        />
        {insecure ? (
          <Text style={st.warn}>
            Plain HTTP: credentials and face images are sent unencrypted. Use only on a trusted LAN for testing; use HTTPS in production.
          </Text>
        ) : null}
        <Text style={st.label}>Username</Text>
        <TextInput style={st.input} value={username} onChangeText={setUsername} autoCapitalize="none" autoCorrect={false} />
        <Text style={st.label}>Password</Text>
        <TextInput style={st.input} value={password} onChangeText={setPassword} secureTextEntry onSubmitEditing={submit} />
        <ErrorBanner message={error} />
        <Button title={user ? "Sign in again" : "Sign in"} onPress={submit} loading={busy} />
        <Text style={st.note}>
          Authorized, consented campus use only. An operator (or admin) account is required to run recognition. Every
          recognition is audit-logged.
        </Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const st = StyleSheet.create({
  wrap: { padding: 20, gap: 8 },
  h1: { fontSize: 22, fontWeight: "700", color: colors.text, marginBottom: 8 },
  label: { color: colors.muted, marginTop: 8 },
  val: { fontSize: 16, color: colors.text, marginBottom: 8 },
  input: { backgroundColor: "#fff", borderWidth: 1, borderColor: colors.border, borderRadius: 8, padding: 12, fontSize: 16 },
  card: { backgroundColor: colors.card, padding: 14, borderRadius: 10, borderWidth: 1, borderColor: colors.border, marginBottom: 8 },
  warn: { color: colors.warn, marginTop: 4 },
  note: { color: colors.muted, marginTop: 16, fontSize: 12 },
});
