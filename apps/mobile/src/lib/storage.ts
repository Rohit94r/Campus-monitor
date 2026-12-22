import { Platform } from "react-native";
import * as SecureStore from "expo-secure-store";

// Token lives in the OS keychain/keystore (expo-secure-store). On web (dev preview only)
// SecureStore is unavailable, so we fall back to sessionStorage.
const web = Platform.OS === "web";

export async function getItem(key: string): Promise<string | null> {
  if (web) return typeof sessionStorage !== "undefined" ? sessionStorage.getItem(key) : null;
  return SecureStore.getItemAsync(key);
}
export async function setItem(key: string, value: string): Promise<void> {
  if (web) {
    sessionStorage.setItem(key, value);
    return;
  }
  await SecureStore.setItemAsync(key, value);
}
export async function removeItem(key: string): Promise<void> {
  if (web) {
    sessionStorage.removeItem(key);
    return;
  }
  await SecureStore.deleteItemAsync(key);
}

export const KEYS = { token: "cf_token", baseUrl: "cf_base_url", user: "cf_user", placeId: "cf_place" };
