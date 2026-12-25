-- Role given to every new member as soon as they join (verification on or off).
ALTER TABLE guild_config ADD COLUMN join_role_id INTEGER;
