// Adds a product to the cart through the shop's API.
document.querySelectorAll(".add-to-cart").forEach((button) => {
  button.addEventListener("click", async () => {
    const product = button.closest(".product").dataset;
    const response = await fetch("/api/cart", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: product.id, quantity: 1 }),
    });
    if (response.ok) {
      document.dispatchEvent(new CustomEvent("cart:updated"));
    }
  });
});
