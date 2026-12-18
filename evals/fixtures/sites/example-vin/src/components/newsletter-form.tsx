"use client";

import { useState } from "react";
import { subscribe } from "@/app/actions";

export default function NewsletterForm() {
  const [done, setDone] = useState(false);

  async function onSubmit(formData: FormData) {
    const result = await subscribe(formData);
    if (result.ok) setDone(true);
  }

  if (done) return <p>Tack! Du är nu prenumerant.</p>;
  return (
    <form action={onSubmit}>
      <input type="email" name="email" required />
      <button type="submit">Prenumerera</button>
    </form>
  );
}
