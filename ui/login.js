const loginForm = document.getElementById('loginForm');
const errorBox = document.getElementById('loginError');
const submitBtn = document.getElementById('loginSubmitBtn');

loginForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  errorBox.textContent = '';
  submitBtn.disabled = true;
  submitBtn.textContent = 'Signing in...';

  const username = document.getElementById('usernameInput').value.trim();
  const password = document.getElementById('passwordInput').value;

  try {
    const res = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      errorBox.textContent = data.detail || 'Invalid username or password.';
      submitBtn.disabled = false;
      submitBtn.textContent = 'Sign In to Bench Console';
      return;
    }
    window.location.assign('/');
  } catch {
    errorBox.textContent = 'Connection error — please retry.';
    submitBtn.disabled = false;
    submitBtn.textContent = 'Sign In to Bench Console';
  }
});
