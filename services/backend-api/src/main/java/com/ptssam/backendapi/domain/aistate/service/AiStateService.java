package com.ptssam.backendapi.domain.aistate.service;

import com.ptssam.backendapi.domain.aistate.dto.AiStatePage;
import com.ptssam.backendapi.domain.aistate.dto.AiStatePutRequest;
import com.ptssam.backendapi.domain.aistate.dto.AiStateWriteResult;
import com.ptssam.backendapi.domain.aistate.entity.AiState;
import com.ptssam.backendapi.domain.aistate.repository.AiStateRepository;
import java.util.List;
import java.util.regex.Pattern;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

@Service
@RequiredArgsConstructor
public class AiStateService {
    static final int DEFAULT_LIMIT = 100;
    static final int MAX_LIMIT = 500;
    static final int MAX_BODY_CHARS = 1_500_000;
    private static final Pattern NAMESPACE = Pattern.compile("[a-z][a-z0-9_]{0,39}");
    private static final Pattern KEY = Pattern.compile("[A-Za-z0-9._:@-]{1,200}");
    private static final Pattern TAG = Pattern.compile("[A-Za-z0-9._:@-]{1,64}");

    private final AiStateRepository repository;

    public Mono<AiState> get(String namespace, String key) {
        validate(namespace, key);
        return repository.find(namespace, key)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "AI 상태가 없습니다.")));
    }

    public Mono<AiStatePage> list(String namespace, String prefix, String tag, String after, Integer limit) {
        validateNamespace(namespace);
        if (prefix != null && !prefix.isEmpty() && !KEY.matcher(prefix).matches()) throw badRequest("prefix 형식이 잘못됐습니다.");
        if (after != null && !after.isEmpty() && !KEY.matcher(after).matches()) throw badRequest("after 형식이 잘못됐습니다.");
        if (tag != null && !TAG.matcher(tag).matches()) throw badRequest("tag 형식이 잘못됐습니다.");
        int size = limit == null ? DEFAULT_LIMIT : limit;
        if (size < 1 || size > MAX_LIMIT) throw badRequest("limit 는 1~" + MAX_LIMIT + " 입니다.");
        // 한 건 더 읽어서 다음 페이지가 있는지 안다.
        return repository.page(namespace, blankToNull(prefix), tag, blankToNull(after), size + 1).collectList()
                .map(rows -> {
                    boolean more = rows.size() > size;
                    List<AiState> items = more ? rows.subList(0, size) : rows;
                    return new AiStatePage(items, more ? items.get(items.size() - 1).key() : null);
                });
    }

    public Mono<AiStateWriteResult> put(String namespace, String key, AiStatePutRequest request) {
        validate(namespace, key);
        if (request == null || request.body() == null || request.body().isNull()) throw badRequest("body 가 필요합니다.");
        if (request.tag() != null && !TAG.matcher(request.tag()).matches()) throw badRequest("tag 형식이 잘못됐습니다.");
        String body = request.body().toString();
        if (body.length() > MAX_BODY_CHARS) throw badRequest("body 가 너무 큽니다.");
        Long expected = request.expectedVersion();
        if (expected == null) return repository.upsert(namespace, key, request.tag(), body);
        if (expected < 0) throw badRequest("expectedVersion 은 0 이상입니다.");
        Mono<AiStateWriteResult> write = expected == 0
                ? repository.insertIfAbsent(namespace, key, request.tag(), body)
                : repository.updateIfVersion(namespace, key, request.tag(), body, expected);
        return write.switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "AI 상태 버전이 맞지 않습니다.")));
    }

    public Mono<Void> delete(String namespace, String key) {
        validate(namespace, key);
        return repository.delete(namespace, key).then();
    }

    private void validate(String namespace, String key) {
        validateNamespace(namespace);
        if (key == null || !KEY.matcher(key).matches()) throw badRequest("key 형식이 잘못됐습니다.");
    }

    private void validateNamespace(String namespace) {
        if (namespace == null || !NAMESPACE.matcher(namespace).matches()) throw badRequest("namespace 형식이 잘못됐습니다.");
    }

    private static String blankToNull(String value) {
        return value == null || value.isEmpty() ? null : value;
    }

    private static ResponseStatusException badRequest(String message) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, message);
    }
}
