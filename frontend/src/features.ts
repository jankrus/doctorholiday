/**
 * The password reset screens (#62) are built against the contract and the mock, but the backend (#61) is
 * not: on a real system the issue endpoint answers 404 for every address (staff would tell a registered
 * patient that they have no account) and the reset cannot succeed. Until #61 is merged the three ways in
 * stay out of sight: the link on the login page, the "Passwort-Codes" tab for `STAFF` and the button in the
 * account list. Set this to `true` in the pull request of #61, together with the end-to-end check.
 */
export const PASSWORD_RESET_ENABLED = false;
