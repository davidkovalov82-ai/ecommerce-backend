#!/bin/sh
# Генерирует /etc/nginx/conf.d/cors_map.conf из GATEWAY_CORS_ALLOWED_ORIGINS.
# По умолчанию список пуст. Wildcard "*" и небезопасные значения игнорируются.
set -eu

OUT="/etc/nginx/conf.d/cors_map.conf"
RAW="${GATEWAY_CORS_ALLOWED_ORIGINS:-}"

{
    echo 'map $http_origin $cors_allow_origin {'
    echo '    default "";'

    if [ -n "${RAW}" ]; then
        OLD_IFS="${IFS}"
        IFS=','
        for item in ${RAW}; do
            # Удаляем начальные и конечные пробелы
            origin="$(printf '%s' "${item}" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
            [ -n "${origin}" ] || continue
            [ "${origin}" != "*" ] || continue
            case "${origin}" in
                http://*|https://*) ;;
                *) continue ;;
            esac
            # Запрещаем пробелы, кавычки и управляющие символы nginx
            case "${origin}" in
                *' '*|*'	'*|*'"'*|*"'"*|*';'*|*'{'*|*'}'*|*'$'*) continue ;;
            esac
            printf '    "%s" "%s";\n' "${origin}" "${origin}"
        done
        IFS="${OLD_IFS}"
    fi

    echo '}'
} > "${OUT}"
