<?php

namespace App\Http\Requests\Worker;

class FindDuplicateMeetingsRequest extends WorkerFormRequest
{
    public function rules(): array
    {
        return [
            'meeting_at' => ['required', 'array', 'list', 'max:200'],
            'meeting_at.*' => ['required', 'string', $this->offsetDatetimeRule()],
        ];
    }
}
