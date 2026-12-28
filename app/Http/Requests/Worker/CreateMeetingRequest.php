<?php

namespace App\Http\Requests\Worker;

class CreateMeetingRequest extends WorkerFormRequest
{
    public function rules(): array
    {
        return [
            'worker_item_id' => ['required', 'uuid:4'],
            'client_id' => ['required', 'integer', 'exists:clients,id'],
            'title' => ['required', 'string', 'max:255'],
            'meeting_at' => [
                'nullable',
                'string',
                $this->offsetDatetimeRule(),
            ],
            'duration_seconds' => ['nullable', 'integer', 'min:0', 'max:2147483647'],
            'language' => ['sometimes', 'string', 'in:ro,en'],
            'start_transcript_server' => ['required', 'boolean'],
        ];
    }
}
