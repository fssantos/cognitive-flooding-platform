#!/bin/bash
# Align the imported dump with this stack: admin password and public URL.
set -euo pipefail

WORDPRESS_PASSWORD="${ADMIN_PASSWORD:-lab-admin-password}"

mysql <<-EOM
	  UPDATE
	    wp_users
	  SET
	    user_login='${WORDPRESS_USER:-admin}',
	    user_pass=MD5('${WORDPRESS_PASSWORD}'),
	    user_nicename='${WORDPRESS_USER:-admin}',
	    user_email='${WORDPRESS_USER:-admin}@email.com',
	    user_url='http://${TARGET_URL:-target}:9090',
	    user_registered=NOW(),
	    display_name='${WORDPRESS_USER:-admin}'
	  WHERE
	    ID=1
EOM

mysql -e "UPDATE wp_options SET option_value='http://${TARGET_URL:-target}:9090' WHERE option_name='siteurl'"
mysql -e "UPDATE wp_options SET option_value='http://${TARGET_URL:-target}:9090' WHERE option_name='home'"
