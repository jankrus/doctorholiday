/**
 * The three ways in to the password reset (#62): the link on the login page, the "Passwort-Codes" tab for
 * `STAFF` and the button in the account list. On since the backend (#61) is built; without it the issue
 * endpoint answers 404 for every address (staff would tell a registered patient that they have no account)
 * and the reset cannot succeed, so switch it off for a backend without A34 and A35.
 */
export const PASSWORD_RESET_ENABLED = true;
