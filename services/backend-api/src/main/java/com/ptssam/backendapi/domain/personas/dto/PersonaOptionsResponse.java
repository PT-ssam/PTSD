package com.ptssam.backendapi.domain.personas.dto;

import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Choice;
import java.util.List;

public record PersonaOptionsResponse(List<Choice> fields, List<Choice> positions,
                                    List<Choice> genders, List<Choice> affinities,
                                    List<PersonaAvatarResponse> avatars) {}
