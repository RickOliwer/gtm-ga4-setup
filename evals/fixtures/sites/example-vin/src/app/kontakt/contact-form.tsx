"use client";

import { useState } from "react";
import { sendContactMessage } from "@/app/actions";

export default function ContactForm() {
  const [status, setStatus] = useState<"idle" | "sent" | "error">("idle");

  async function onSubmit(formData: FormData) {
    const result = await sendContactMessage(formData);
    setStatus(result.ok ? "sent" : "error");
  }

  if (status === "sent") return <p>Tack för ditt meddelande!</p>;
  return (
    <form action={onSubmit}>
      <input name="name" required />
      <input type="email" name="email" required />
      <textarea name="message" required />
      <button type="submit">Skicka</button>
      {status === "error" && <p>Något gick fel.</p>}
    </form>
  );
}
