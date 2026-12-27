import { describe, it, expect } from "vitest";
import { channelName } from "./notifRules";

// Settings showed channels in capitals ("EMAIL", "CHAT", "WHATSAPP"). Plain names instead.
describe("channelName", () => {
  it("names each channel in plain case", () => {
    expect(channelName("email")).toBe("Email");
    expect(channelName("sms")).toBe("SMS");
    expect(channelName("whatsapp")).toBe("WhatsApp");
    expect(channelName("chat")).toBe("Chat");
    expect(channelName("push")).toBe("In-app / push");
  });
  it("never shouts an unknown channel and shows a dash for none", () => {
    expect(channelName("telegram")).toBe("Telegram");
    expect(channelName(undefined)).toBe("—");
    expect(channelName("")).toBe("—");
  });
});
