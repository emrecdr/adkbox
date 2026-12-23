/** Deletes a user. Only administrators may do this. */

interface Users {
  isAdmin(userId: string): Promise<boolean>;
  remove(userId: string): Promise<void>;
}

export async function deleteUser(users: Users, callerId: string, userId: string): Promise<number> {
  if (!users.isAdmin(callerId)) {
    return 403;
  }
  await users.remove(userId);
  return 204;
}
